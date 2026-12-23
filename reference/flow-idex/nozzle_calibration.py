# Guided calibration for the Craftbot Flow IDEX, modelled on the stock wizard
#
# The build plate is wired to an input that goes low when a nozzle touches
# bare metal, and a BL-Touch sits on the left head. The guide goes through:
#  1. sheet with the bare side up: left nozzle and BL-Touch touch one spot
#  2. printing side up: plate edges, nozzle heights on the bare front strip,
#     and the calibration hole with both nozzles for the X/Y offset
#  3. levelling knobs     4. bed maps at several temperatures
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging, re
from . import homing

HEADS = ("left", "right")

class NozzleCalibration:
    def __init__(self, config):
        self.printer = config.get_printer()
        gf = config.getfloat
        pair = lambda o, d=None: config.getfloatlist(o, d, count=2)
        # Where to touch (nozzle coordinates)
        # 'hole' and 'tap_spot' count from the left edge of the plate
        self.hole = pair('hole')
        self.tap_spot = pair('tap_spot')            # strip, both nozzles
        self.bare_spot = pair('bare_spot')          # flipped sheet
        self.center = pair('bed_center')
        self.edge_spot = [pair('left_edge_spot'), pair('right_edge_spot')]
        self.edge_start = [gf('left_edge_start', 0.),
                           gf('right_edge_start', 445.)]
        self.hole_reach = gf('hole_reach', 8., above=1., maxval=12.)
        self.side_depth = gf('side_depth', .5, above=.1, maxval=1.5)
        self.knobs = []
        for i in range(1, 5):
            p = pair('knob%d' % i, None)
            if p is not None:
                self.knobs.append((config.get('knob%d_name' % i), p))
        self.knob_tolerance = gf('knob_tolerance', .1, above=0.)
        # Sheet check before each print: BL-Touch points (pin positions)
        self.sheet_points = []
        for i, (name, d) in enumerate((('Front', (222., 40.)),
                                       ('Back left', (35., 240.)),
                                       ('Back right', (365., 240.)))):
            self.sheet_points.append(
                (name, config.getfloatlist('sheet_check%d' % (i + 1), d,
                                           count=2)))
        self.sheet_tolerance = gf('sheet_check_tolerance', .15, above=0.)
        self.clean_z = gf('clean_z', 40., above=10.)    # room to brush
        self.swap_z = gf('swap_z', 150., above=10.)     # room for the sheet
        self.bed_temp = gf('bed_temp', 60., minval=0., maxval=110.)
        self.nozzle_temp = gf('nozzle_temp', 200., minval=0., maxval=230.)
        self.soak = gf('soak_time', 120., minval=0.)
        self.sheet_soak = gf('sheet_soak_time', 60., minval=0.)
        self.unload_temp = gf('unload_temp', 220., minval=180., maxval=260.)
        self.map_temps = config.getfloatlist('map_temps', (60., 80., 100.))
        # Tapping
        self.tap_speed = gf('tap_speed', 3., above=0., maxval=5.)
        self.retract = gf('retract', .4, above=.1)
        self.discard = config.getint('discard_taps', 2, minval=0)
        self.max_taps = config.getint('max_taps', 12, minval=6)
        self.tolerance = gf('tolerance', .06, above=0.)
        self.max_press = gf('max_press', .8, above=0., maxval=1.5)
        # Results, written by SAVE_CONFIG
        self.t1 = [gf('t1_x', 0.), gf('t1_y', 0.), gf('t1_z', 0.)]
        self.sheet = gf('sheet_thickness', 0., minval=-1., maxval=1.5)
        zc = config.getsection('stepper_z')
        self.z_min = zc.getfloat('position_min')
        ppins = self.printer.lookup_object('pins')
        self.endstop = ppins.setup_pin('endstop', config.get('pin'))
        self.printer.register_event_handler('klippy:mcu_identify',
                                            self._handle_identify)
        self.gcode = self.printer.lookup_object('gcode')
        self.step = None            # what Next will do
        self.bl_on = False
        self.start = 1
        self.live = None            # state of the repeated knob measurement
        self.knob_sign = 1
        self.reactor = self.printer.get_reactor()
        self.live_timer = self.reactor.register_timer(self._live_event)
        self.data = {}
        for name, desc in [
                ('GUIDED_CALIBRATION', "Guided calibration of the printer"),
                ('CALIBRATION_NEXT', "Next step of the guided calibration"),
                ('CALIBRATION_CANCEL', "Stop the guided calibration"),
                ('LOAD_BED_MAP', "Load the bed map for a bed temperature"),
                ('ADD_BED_MAP', "Measure a bed map for another bed "
                                "temperature (BED=70)"),
                ('CALIBRATION_SAVE', "Save the calibration and restart"),
                ('CALIBRATION_DISCARD', "Forget the calibration and restart"),
                ('SHEET_CHECK', "Check with the BL-Touch that the sheet "
                                "lies flat, before a print"),
                ('PRINT_TOOLS', "Find out whether the file being printed "
                                "uses the right head")]:
            self.gcode.register_command(name, getattr(self, 'cmd_' + name),
                                        desc=desc)
    def _handle_identify(self):
        # All motors stop on contact, so that touches in X, Y and Z work
        kin = self.printer.lookup_object('toolhead').get_kinematics()
        for stepper in kin.get_steppers():
            self.endstop.add_stepper(stepper)
    def get_status(self, eventtime):
        return {'t1_x': self.t1[0], 't1_y': self.t1[1], 't1_z': self.t1[2],
                'sheet_thickness': self.sheet,
                'step': self.step[0] if self.step else ''}
    def _err(self, msg):
        return self.printer.command_error(msg)

    # ---- screen ----
    def _screen(self, title, lines, buttons=()):
        raw = self.gcode.respond_raw
        raw("// action:prompt_end")
        raw("// action:prompt_begin Calibration: " + title)
        for l in lines:
            raw("// action:prompt_text " + l)
        for label, cmd, color in buttons:
            raw("// action:prompt_footer_button %s|%s|%s" % (label, cmd, color))
        raw("// action:prompt_show")
    def _busy(self, text):
        self._screen("please wait", [text, "Keep your hands out of the printer."])
    def _ask(self, name, func, title, lines, label="Next"):
        self.step = (name, func)
        self._screen(title, lines, [
            (label, "CALIBRATION_NEXT", "primary"),
            ("Stop", "CALIBRATION_CANCEL", "error")])

    # ---- motion ----
    def _run(self, script):
        self.gcode.run_script_from_command(script)
    def _move(self, x=None, y=None, z=None, speed=80.):
        self.printer.lookup_object('toolhead').manual_move([x, y, z], speed)
    def _pos(self):
        return list(self.printer.lookup_object('toolhead').get_position())
    def _homed(self):
        toolhead = self.printer.lookup_object('toolhead')
        axes = toolhead.get_status(
            self.printer.get_reactor().monotonic())['homed_axes']
        return all(a in axes for a in 'xyz')
    def _plate_down(self):
        if self._homed() and self._pos()[2] < self.clean_z:
            self._move(z=self.clean_z, speed=10.)
    def _select(self, head):
        self._run("T%d" % head)
        # The stock firmware also switches the extruder motors off
        self._run("SET_STEPPER_ENABLE STEPPER=extruder ENABLE=0\n"
                  "SET_STEPPER_ENABLE STEPPER=extruder1 ENABLE=0")
    def _in_contact(self):
        toolhead = self.printer.lookup_object('toolhead')
        toolhead.wait_moves()
        return bool(self.endstop.query_endstop(toolhead.get_last_move_time()))
    def _touch(self, axis, target):
        # Move one axis until contact: returns the position, or None
        if self._in_contact():
            raise self._err("The plate reports contact before a touch. "
                            "Clean the nozzle.")
        pos = self._pos()
        # never aim past the axis limits (the hole lies close to Y 0)
        th = self.printer.lookup_object('toolhead')
        st = th.get_status(self.reactor.monotonic())
        target = min(max(target, st['axis_minimum'][axis]),
                     st['axis_maximum'][axis])
        pos[axis] = target
        hmove = homing.HomingMove(self.printer, [(self.endstop, "plate")])
        trig = hmove.homing_move(pos, self.tap_speed, probe_pos=True,
                                 check_triggered=False)
        if abs(trig[axis] - target) < .02:     # no contact: end of the move
            return None
        return trig[axis]
    def _tap(self, head, spot, expected, press):
        # Quick taps; the first ones push soft plastic aside
        self._select(head)
        self._move(spot[0], spot[1])
        self._move(z=expected + 1.5, speed=10.)
        floor = max(expected - press, self.z_min)
        taps = []
        good = None
        while len(taps) < self.max_taps:
            z = self._touch(2, floor)
            if z is None:
                self._move(z=self.clean_z, speed=10.)
                raise self._err("The %s nozzle found no bare metal at "
                                "X%.0f Y%.0f." % (HEADS[head], *spot))
            taps.append(z)
            self._move(z=self._pos()[2] + self.retract, speed=10.)
            # the thin sheet bends under the nozzle and may follow it up
            lift = self.retract
            while self._in_contact():
                if lift >= 2.:
                    self._move(z=self.clean_z, speed=10.)
                    raise self._err("The %s nozzle stays in contact after "
                                    "lifting 2 mm. Brass hair on the nozzle?"
                                    % (HEADS[head],))
                self._move(z=self._pos()[2] + .2, speed=10.)
                lift += .2
            last = sorted(taps[self.discard:][-4:])
            if len(last) == 4 and last[-1] - last[0] <= self.tolerance:
                good = last
                break
        self.gcode.respond_info("%s nozzle taps: %s" % (
            HEADS[head], " ".join("%.3f" % t for t in taps)))
        if good is None:
            self._move(z=self.clean_z, speed=10.)
            raise self._err("Taps of the %s nozzle do not agree. "
                            "Brush it again." % (HEADS[head],))
        return (good[1] + good[2]) / 2.
    def _bl(self, spot, quick=False):
        # Height at which the BL-Touch triggers, with its pin over 'spot'
        probe = self.printer.lookup_object('probe')
        xo, yo, zo = probe.get_offsets()
        if not quick:
            self._select(0)
        self._run("BED_MESH_CLEAR")
        if self._pos()[2] < 8.:
            self._move(z=8., speed=10.)
        self._move(spot[0] - xo, spot[1] - yo)
        self._move(z=8., speed=10.)
        self._bl_power(True)
        self._run("PROBE SAMPLES=1" if quick else "PROBE")
        res = probe.get_status(0.)['last_probe_position']
        self._move(z=8., speed=10.)
        return res[2] + zo
    def _bl_power(self, on):
        # The BL-Touch is powered only while it is used. After power-up it
        # tests itself (the pin goes down and up), so only switch it on with
        # the nozzle at least 8 mm above the bed.
        if on == self.bl_on:
            return
        if self.printer.lookup_object('output_pin _bltouch_power', None) is None:
            return
        self._run("SET_PIN PIN=_bltouch_power VALUE=%d" % (1 if on else 0,))
        self.bl_on = on
        if on:
            self._run("G4 P2500")
    def _edge(self, head, surface):
        # From outside the plate, just below its surface, move in until contact
        x0 = self.edge_start[head]
        self._select(head)
        self._move(z=max(self._pos()[2], surface + 5.), speed=10.)
        self._move(x0, self.edge_spot[head][1])
        self._move(z=surface + 2., speed=10.)
        if self._touch(2, surface - self.side_depth) is not None:
            raise self._err("The %s nozzle is not beside the plate."
                            % (HEADS[head],))
        x = self._touch(0, self.edge_spot[head][0])
        self._move(x=x0)
        self._move(z=surface + 5., speed=10.)
        if x is None:
            raise self._err("The %s nozzle did not find the edge of the plate."
                            % (HEADS[head],))
        return x
    def _hole(self, head, guess, surface):
        # Enter the hole, then touch its sides; three rounds
        self._select(head)
        depth = surface - self.side_depth
        for dx, dy in ((0, 0), (2, 0), (-2, 0), (0, 2), (0, -2),
                       (4, 0), (-4, 0)):
            self._move(z=surface + 1.5, speed=10.)
            center = [guess[0] + dx, guess[1] + dy]
            self._move(*center)
            if self._touch(2, depth) is None:
                break
        else:
            self._move(z=self.clean_z, speed=10.)
            raise self._err("The %s nozzle did not find the calibration hole."
                            % (HEADS[head],))
        width = [0., 0.]
        for rnd in range(3):
            for axis in (0, 1):
                edges = []
                for sign in (1., -1.):
                    e = self._touch(axis, center[axis] + sign * self.hole_reach)
                    if e is None:
                        self._move(z=self.clean_z, speed=10.)
                        raise self._err("The %s nozzle left the calibration "
                                        "hole." % (HEADS[head],))
                    edges.append(e)
                    back = [None, None]
                    back[axis] = center[axis]
                    self._move(back[0], back[1], speed=10.)
                center[axis] = sum(edges) / 2.
                width[axis] = edges[0] - edges[1]
                back = [None, None]
                back[axis] = center[axis]
                self._move(back[0], back[1], speed=10.)
        self._move(z=surface + 5., speed=10.)
        self.gcode.respond_info("%s nozzle: hole at X%.3f Y%.3f, play %.2f x "
                                "%.2f mm" % (HEADS[head], center[0], center[1],
                                             width[0], width[1]))
        return center, width

    # ---- heating ----
    def _temps(self):
        heaters = self.printer.lookup_object('heaters')
        now = self.reactor.monotonic()
        out = []
        for name, label in (('heater_bed', 'Bed'), ('extruder', 'Left'),
                            ('extruder1', 'Right')):
            temp, target = heaters.lookup_heater(name).get_temp(now)
            out.append((name, label, temp, target))
        return out
    def _temp_line(self):
        return "   ".join(
            "%s %.0f / %.0f C" % (l, t, g) if g else "%s %.0f C (off)" % (l, t)
            for n, l, t, g in self._temps())
    def _show_heat(self, title, extra=None):
        lines = [title, self._temp_line()]
        if extra:
            lines.append(extra)
        lines.append("Keep your hands out of the printer.")
        self._screen("please wait", lines)
    def _wait_temps(self, title, minimum):
        # minimum: {heater name: lowest temperature}; shows the temperatures
        # while they rise
        dry = self.printer.get_start_args().get('debugoutput') is not None
        last = 0.
        while True:
            temps = {n: t for n, l, t, g in self._temps()}
            done = dry or all(temps[n] >= m for n, m in minimum.items())
            now = self.reactor.monotonic()
            if done or now - last >= 4.:
                self._show_heat(title)
                last = now
            if done:
                return
            self._run("G4 P1000")
    def _heat(self, bed, nozzles, title=None):
        title = title or ("Heating: bed %.0f C, nozzles %.0f C." % (bed, nozzles)
                          if nozzles else "Heating the bed to %.0f C." % (bed,))
        self._run("M140 S%.1f" % (bed,))
        if bed:
            self._wait_temps(title, {'heater_bed': bed - 2.})
        temps = {n: t for n, l, t, g in self._temps()}
        hot = all(temps[n] >= v - 5. for n, v in (('heater_bed', bed),
                  ('extruder', nozzles), ('extruder1', nozzles)))
        soak = self.sheet_soak if hot else self.soak
        self._run("M104 T0 S%.1f\nM104 T1 S%.1f" % (nozzles, nozzles))
        dry = self.printer.get_start_args().get('debugoutput') is not None
        for i in range(int(soak)):
            if i % 4 == 0 and not dry:
                left = int(soak) - i
                self._show_heat(title, "Letting the heat settle: %d:%02d left."
                                % (left // 60, left % 60))
            self._run("G4 P1000")
        if nozzles:
            self._wait_temps(title, {'extruder': nozzles - 2.,
                                     'extruder1': nozzles - 2.})
    def _set_z_endstop(self, delta):
        # Shift the Z zero by 'delta' and home again
        rail = self.printer.lookup_object('toolhead').get_kinematics().rails[2]
        rail.position_endstop -= delta
        cfg = self.printer.lookup_object('configfile')
        cfg.set('stepper_z', 'position_endstop', "%.3f"
                % (rail.position_endstop,))
        self._run("G28")

    # ---- the guide ----
    def _refuse_while_printing(self, gcmd):
        ps = self.printer.lookup_object('print_stats', None)
        if ps is not None and ps.get_status(
                self.printer.get_reactor().monotonic())['state'] in (
                    'printing', 'paused'):
            raise gcmd.error("A print is running. Finish or cancel it "
                             "before calibrating.")
    def cmd_GUIDED_CALIBRATION(self, gcmd):
        start = gcmd.get_int('STEP', 1, minval=1, maxval=4)
        # it starts by switching the heaters off and homing: never mid-print
        self._refuse_while_printing(gcmd)
        self.data = {}
        self.live = None
        self._run("TURN_OFF_HEATERS\nBED_MESH_CLEAR\nMODE_SINGLE\nG28\nT0")
        self._move(z=self.swap_z if start <= 2 else self.clean_z, speed=10.)
        self.start = start
        self._ask_filament()
    def _ask_filament(self):
        self.step = ('filament', self._start_step)
        self._screen("filament", [
            "Both heads must be EMPTY: no filament in the nozzles.",
            "Plastic in a nozzle spoils the touch measurements.",
            "If filament is loaded, press Unload filament."], [
            ("Nozzles are empty", "CALIBRATION_NEXT", "primary"),
            ("Unload filament", "CALIBRATION_NEXT UNLOAD=1", "secondary"),
            ("Stop", "CALIBRATION_CANCEL", "error")])
    def _unload(self):
        t = self.unload_temp
        self._run("M104 T0 S%.1f\nM104 T1 S%.1f" % (t, t))
        self._wait_temps("Heating both nozzles to %.0f C to unload." % (t,),
                         {'extruder': t - 3., 'extruder1': t - 3.})
        self._busy("Unloading both heads.")
        for ex in ('extruder', 'extruder1'):
            self._run("ACTIVATE_EXTRUDER EXTRUDER=%s\nM83\nG92 E0\n"
                      "G1 E5 F300\nG1 E-20 F1800\nG1 E-60 F900\nM400" % (ex,))
        self._run("ACTIVATE_EXTRUDER EXTRUDER=extruder\nM104 T0 S0\nM104 T1 S0")
        self._select(0)
        self.step = ('filament', self._start_step)
        self._screen("filament", [
            "Pull both filaments out of the heads now.",
            "The nozzles are HOT. Do not touch them.",
            "When both heads are empty, press Next."], [
            ("Next", "CALIBRATION_NEXT", "primary"),
            ("Unload again", "CALIBRATION_NEXT UNLOAD=1", "secondary"),
            ("Stop", "CALIBRATION_CANCEL", "error")])
    def _start_step(self):
        start = self.start
        if start == 1:
            self._ask('bare_side', self._do_bare_heat, "step 1 of 4, bare side", [
                "Lift the magnetic sheet off and turn it over:",
                "Kapton side DOWN, bare metal UP. Wipe the metal clean.",
                "Then take your hands out and press Next. Bed and nozzles heat up."])
        elif start == 2:
            self._ask('print_side', self._do_heat_heads, "step 2 of 4, heads", [
                "The Kapton side must be UP, and the front metal strip clean.",
                "Take your hands out and press Next. Bed and nozzles heat up."])
        elif start == 3:
            self._ask('knobs', self._do_knobs, "step 3 of 4, level the bed",
                      ["Kapton side UP, bed empty. Press Next."])
        else:
            self._ask('maps', self._do_maps, "step 4 of 4, bed maps",
                      ["Kapton side UP, bed empty. Press Next."])
    def cmd_CALIBRATION_SAVE(self, gcmd):
        # close the window first, or the web page shows it again after restart
        self.gcode.respond_raw("// action:prompt_end")
        self._run("SAVE_CONFIG")
    def cmd_CALIBRATION_DISCARD(self, gcmd):
        self.gcode.respond_raw("// action:prompt_end")
        self._run("FIRMWARE_RESTART")
    def cmd_CALIBRATION_CANCEL(self, gcmd):
        self.step = self.live = None
        self._bl_power(False)
        self.gcode.respond_raw("// action:prompt_end")
        self._plate_down()
        self._run("TURN_OFF_HEATERS")
    def cmd_CALIBRATION_NEXT(self, gcmd):
        if self.step is None:
            raise gcmd.error("Start with CALIBRATE_PRINTER")
        step, self.step = self.step, None
        self.live = None
        if gcmd.get_int('KNOB', 0):
            step = ('knob', self._first_knob)
        if gcmd.get_int('UNLOAD', 0):
            step = ('unload', self._unload)
        if not self._homed():
            raise gcmd.error("The motors were off. Start the calibration again")
        try:
            step[1]()
        except self.printer.command_error as e:
            if self.printer.is_shutdown():
                raise
            logging.exception("calibration step %s", step[0])
            self.gcode.respond_info("Calibration: " + str(e))
            self._plate_down()
            self._ask(step[0], step[1], "problem", [
                str(e), "Check it, brush the nozzles if needed,",
                "take your hands out and press Try again."], "Try again")
    BRUSH = ["Brush BOTH nozzle tips now. They are HOT.",
             "Brush across the flat tip, and leave no brass hairs.",
             "Take brush and hands out, then press Next."]
    def _do_bare_heat(self):
        self._busy("Heating to %.0f C bed, %.0f C nozzles."
                   % (self.bed_temp, self.nozzle_temp))
        self._move(z=self.clean_z, speed=10.)
        self._heat(self.bed_temp, self.nozzle_temp)
        self._ask('bare_tap', self._do_bare, "step 1 of 4, brush", self.BRUSH)
    def _do_bare(self):
        self._busy("Left nozzle and BL-Touch touch the same spot.")
        # The flipped sheet lies as high as the bare strip does
        expected = -self.sheet
        try:
            z = self._tap(0, self.bare_spot, expected, self.max_press)
        except self.printer.command_error as e:
            if 'no bare metal' not in str(e):
                raise
            self._move(z=self.swap_z, speed=10.)
            raise self._err("No bare metal found: the Kapton side seems to be "
                            "UP. Turn the sheet over: Kapton DOWN, bare metal UP.")
        self._move(z=z + 8., speed=10.)
        offset = self._bl(self.bare_spot) - z
        if not .3 < offset < 6.:
            raise self._err("BL-Touch offset %.2f mm is not plausible." % offset)
        probe = self.printer.lookup_object('probe')
        probe.probe_offsets.z_offset = offset
        self.printer.lookup_object('configfile').set(
            'bltouch', 'z_offset', "%.3f" % (offset,))
        self.gcode.respond_info("BL-Touch triggers %.3f mm above the nozzle"
                                % (offset,))
        self._bl_power(False)
        self._move(x=self.edge_start[0])
        self._move(z=self.swap_z, speed=10.)
        self._ask('print_side', self._do_heat_heads, "step 2 of 4, heads", [
            "BL-Touch offset: %.2f mm." % (offset,),
            "Turn the sheet back: Kapton side UP. The nozzles are HOT.",
            "Wipe the bare strip at the front, and press Next."])
    def _do_heat_heads(self):
        self._busy("Checking temperatures.")
        self._move(z=self.clean_z, speed=10.)
        self._heat(self.bed_temp, self.nozzle_temp)
        self._ask('heads', self._do_heads, "step 2 of 4, brush", self.BRUSH)
    def _do_heads(self):
        self._busy("Measuring both heads.")
        strip = -self.sheet
        left = [self._tap(0, self.edge_spot[0], strip, self.max_press)]
        edges = [self._edge(0, left[0])]
        right = [self._tap(1, self.edge_spot[1], strip, self.max_press)]
        edges.append(self._edge(1, right[0]))
        # Same spot for both nozzles, so that a tilted bed does not matter
        spot = [edges[0] + self.tap_spot[0], self.tap_spot[1]]
        z0 = self._tap(0, spot, strip, self.max_press)
        z1 = self._tap(1, spot, strip, self.max_press)
        if abs(z1 - z0) > 1.:
            raise self._err("The heads differ by %.2f mm in height. Loosen the "
                            "right head, push it down and tighten it."
                            % (z1 - z0,))
        guess = [edges[0] + self.hole[0], self.hole[1]]
        self.gcode.respond_info("Plate edges: %.2f and %.2f" % tuple(edges))
        c0, w0 = self._hole(0, guess, z0)
        # start the right nozzle where the saved offset says the hole is
        c1, w1 = self._hole(1, [c0[0] + self.t1[0], c0[1] + self.t1[1]], z1)
        if max(abs(w0[0] - w1[0]), abs(w0[1] - w1[1])) > .4:
            raise self._err("The nozzles measured the hole differently.")
        self.t1 = [c1[0] - c0[0], c1[1] - c0[1], z1 - z0]
        self.data['strip'] = z0
        cfg = self.printer.lookup_object('configfile')
        for i, axis in enumerate('xyz'):
            cfg.set('nozzle_calibration', 't1_' + axis, "%.3f" % (self.t1[i],))
        self._run("T0")
        self._plate_down()
        self._run("M104 T0 S0\nM104 T1 S0")
        self._ask('knobs', self._do_knobs, "step 3 of 4, level the bed", [
            "Right head: X %.2f, Y %.2f, Z %.2f mm." % tuple(self.t1),
            "The nozzles cool down now. Leave the Kapton side UP.",
            "Take your hands out and press Next."])
    def _do_knobs(self):
        if not self.knobs:
            return self._do_maps()
        self._busy("The BL-Touch measures the bed at the three knobs.")
        self._run("M140 S%.1f\nTEMPERATURE_WAIT SENSOR=heater_bed MINIMUM=%.1f"
                  % (self.bed_temp, self.bed_temp - 2.))
        z = [self._bl(p) for n, p in self.knobs]
        mid = (max(z) + min(z)) / 2.
        lines = []
        level = True
        for (name, p), h in zip(self.knobs, z):
            d = h - mid
            if abs(d) <= self.knob_tolerance:
                lines.append("%s knob: good (%+.2f mm)" % (name, d))
            else:
                level = False
                lines.append("%s knob: %.2f mm too %s" % (
                    name, abs(d), "high" if d > 0. else "low"))
        for l in lines:
            self.gcode.respond_info(l)
        self._plate_down()
        self.data['target'] = mid
        if level:
            self.step = ('maps', self._do_maps)
            self._screen("step 3 of 4, bed is level", lines, [
                ("Next", "CALIBRATION_NEXT", "primary"),
                ("Adjust anyway", "CALIBRATION_NEXT KNOB=1", "secondary"),
                ("Stop", "CALIBRATION_CANCEL", "error")])
        else:
            self._ask('knob', self._first_knob, "step 3 of 4, level the bed",
                      lines + ["Next: the BL-Touch keeps touching at one knob",
                               "while you turn it. Mind your fingers: the bed "
                               "moves and is warm."])
    def _first_knob(self):
        self._start_live(0)
    def _next_knob(self):
        i = self.live_index + 1
        if i < len(self.knobs):
            self._start_live(i)
        else:
            self._do_knobs()        # check all of them again
    def _start_live(self, index):
        self.live_index = index
        self.step = ('knob%d' % index, self._next_knob)
        self._select(0)
        self.live = {'ok': 0, 'best': None, 'shown': None,
                     'until': self.reactor.monotonic() + 900.}
        self.reactor.update_timer(self.live_timer, self.reactor.NOW)
    def _live_event(self, eventtime):
        if self.live is None or self.printer.is_shutdown():
            return self.reactor.NEVER
        # Between two touches other commands (Next, Stop) get their turn
        with self.gcode.get_mutex():
            if self.live is None:
                return self.reactor.NEVER
            try:
                if not self._homed():
                    raise self._err("The motors were switched off.")
                if eventtime > self.live['until']:
                    raise self._err("No button pressed for 15 minutes.")
                self._live_step()
            except self.printer.command_error as e:
                self.live = None
                if self.printer.is_shutdown():
                    return self.reactor.NEVER
                logging.exception("calibration knob")
                self._plate_down()
                self._ask('knobs', self._do_knobs, "problem",
                          [str(e), "Press Try again."], "Try again")
                return self.reactor.NEVER
        return self.reactor.monotonic() + .3
    def _live_step(self):
        name, spot = self.knobs[self.live_index]
        live = self.live
        d = self._bl(spot, quick=True) - self.data['target']
        if abs(d) <= self.knob_tolerance:
            live['ok'] += 1
            live['best'] = abs(d)
        else:
            live['ok'] = 0
            if live['best'] is None or abs(d) < live['best']:
                live['best'] = abs(d)
            elif abs(d) > live['best'] + .15:
                # It got worse: the knob turns the other way
                self.knob_sign = -self.knob_sign
                live['best'] = abs(d)
        if live['ok'] >= 3:
            what = "OK. Press Next."
        elif live['ok']:
            what = "Good. Hold still..."
        else:
            right = (d > 0.) == (self.knob_sign > 0)
            what = "Turn to the %s, %s" % (
                ("RIGHT", "tighten") if right else ("LEFT", "loosen"))
        shown = (what, round(d * 20.))
        if shown == live['shown']:
            return
        live['shown'] = shown
        self._screen("%s knob" % (name,), [
            what, "Bed: %.2f mm too %s" % (abs(d), "high" if d > 0. else "low"),
            "Left and right as seen from below the bed."], [
            ("Next" if live['ok'] >= 3 else "Skip", "CALIBRATION_NEXT",
             "primary" if live['ok'] >= 3 else "secondary"),
            ("Stop", "CALIBRATION_CANCEL", "error")])
    def _do_maps(self):
        self._busy("Measuring the printing surface.")
        self._run("M104 T0 S0\nM104 T1 S0\nM140 S%.1f\n"
                  "TEMPERATURE_WAIT SENSOR=heater_bed MINIMUM=%.1f"
                  % (self.bed_temp, self.bed_temp - 2.))
        # Z zero = printing surface in the middle of the bed
        zo = self.printer.lookup_object('probe').get_offsets()[2]
        surface = self._bl(self.center) - zo
        if abs(surface) > 2.:
            raise self._err("The bed is %.2f mm off. Use the knobs." % surface)
        if 'strip' in self.data:
            self.sheet = surface - self.data.pop('strip')
        else:
            self.sheet += surface
        self.printer.lookup_object('configfile').set(
            'nozzle_calibration', 'sheet_thickness', "%.3f" % (self.sheet,))
        self._set_z_endstop(surface)
        for t in self.map_temps:
            self._heat(t, 0., "Bed map at %.0f C: heating the bed." % (t,))
            self._busy("Bed map at %.0f C: the BL-Touch measures the bed." % (t,))
            if self._pos()[2] < 8.:
                self._move(z=8., speed=10.)
            self._bl_power(True)
            self._run("BED_MESH_CALIBRATE PROFILE=bed_%d" % (t,))
        self._bl_power(False)
        self._plate_down()
        self._run("TURN_OFF_HEATERS")
        self._screen("finished", [
            "Right head: X %.2f, Y %.2f, Z %.2f mm." % tuple(self.t1),
            "Press Save. Klipper restarts."],
            [("Save", "CALIBRATION_SAVE", "primary"),
             ("Discard", "CALIBRATION_DISCARD", "error")])
    def _best_map(self, bed):
        mesh = self.printer.lookup_object('bed_mesh', None)
        names = []
        if mesh is not None:
            names = [n for n in mesh.pmgr.get_profiles()
                     if n.startswith('bed_')]
        if not names:
            return None
        return min(names, key=lambda n: abs(float(n[4:]) - bed))
    def cmd_LOAD_BED_MAP(self, gcmd):
        best = self._best_map(gcmd.get_float('BED', 60.))
        if best is None:
            if gcmd.get_int('REQUIRED', 0):
                # START_PRINT: a new or reset printer has unknown nozzle
                # heights, sheet and bed, so it must not print
                self._run("TURN_OFF_HEATERS")
                raise gcmd.error("This printer is not calibrated yet. Press "
                                 "Calibrate on the touch screen (or run "
                                 "CALIBRATE_PRINTER) before printing.")
            gcmd.respond_info("No bed map yet: press Calibrate on the touch screen")
            return
        self._run("BED_MESH_PROFILE LOAD=" + best)
        gcmd.respond_info("Bed map %s loaded (bed %.0f C)"
                          % (best, gcmd.get_float('BED', 60.)))
    def cmd_ADD_BED_MAP(self, gcmd):
        # One more bed map, measured like the maps of the calibration (same
        # heat soak, BL-Touch on the left head); Save keeps it
        t = gcmd.get_int('BED', minval=40, maxval=110)
        self._refuse_while_printing(gcmd)
        if self._best_map(t) is None:
            raise gcmd.error("This printer is not calibrated yet. Press "
                             "Calibrate on the touch screen first: it makes "
                             "the first bed maps.")
        self.step = self.live = None
        try:
            self._run("BED_MESH_CLEAR\nMODE_SINGLE\nG28\nT0")
            if self._pos()[2] < 8.:
                self._move(z=8., speed=10.)
            self._heat(float(t), 0., "Bed map at %d C: heating the bed." % (t,))
            self._busy("Bed map at %d C: the BL-Touch measures the bed." % (t,))
            if self._pos()[2] < 8.:
                self._move(z=8., speed=10.)
            self._bl_power(True)
            self._run("BED_MESH_CALIBRATE PROFILE=bed_%d" % (t,))
        except self.printer.command_error:
            if not self.printer.is_shutdown():
                self._bl_power(False)
                self.gcode.respond_raw("// action:prompt_end")
                self._plate_down()
                self._run("TURN_OFF_HEATERS")
            raise
        self._bl_power(False)
        self._plate_down()
        self._run("TURN_OFF_HEATERS")
        self._screen("finished", [
            "The bed map for %d C (bed_%d) is measured." % (t, t),
            "Prints with the bed near %d C will use it." % (t,),
            "Press Save to keep it. Klipper restarts."],
            [("Save", "CALIBRATION_SAVE", "primary"),
             ("Discard", "CALIBRATION_DISCARD", "error")])
    def cmd_SHEET_CHECK(self, gcmd):
        best = self._best_map(gcmd.get_float('BED', 60.))
        if best is None:
            # a new or reset printer: nozzle heights, sheet and bed unknown
            self._run("TURN_OFF_HEATERS")
            raise gcmd.error("This printer is not calibrated yet. Press "
                             "Calibrate on the touch screen (or run "
                             "CALIBRATE_PRINTER) before printing.")
        self._run("BED_MESH_PROFILE LOAD=" + best)
        mesh = self.printer.lookup_object('bed_mesh').get_mesh()
        expected = [mesh.calc_z(x, y) for n, (x, y) in self.sheet_points]
        zo = self.printer.lookup_object('probe').get_offsets()[2]
        diff = []
        try:
            for (name, spot), exp in zip(self.sheet_points, expected):
                diff.append(self._bl(spot) - zo - exp)
        finally:
            self._bl_power(False)
        self._run("BED_MESH_CLEAR")
        self._move(z=10., speed=10.)
        self._move(x=self.edge_start[0])
        report = ", ".join("%s %+.2f" % (n, d) for (n, p), d
                           in zip(self.sheet_points, diff))
        gcmd.respond_info("Sheet check against %s (mm): %s" % (best, report))
        bad = [(n, d) for (n, p), d in zip(self.sheet_points, diff)
               if abs(d) > self.sheet_tolerance]
        if not bad:
            return
        self._run("TURN_OFF_HEATERS")
        if len(bad) == len(diff) and max(diff) < -self.sheet_tolerance:
            msg = "The bed is %.2f mm too low everywhere: is the sheet on?" % (
                -max(diff),)
        else:
            msg = "Sheet not lying flat: " + ", ".join(
                "%s %+.2f mm" % (n, d) for n, d in bad) + (
                ". Check for dirt under the sheet, and that it sits on the "
                "tabs at the back.")
        raise gcmd.error(msg)

    def cmd_PRINT_TOOLS(self, gcmd):
        # Reads the file being printed and tells the tool macros:
        #  - which heads push plastic out (uses_t0 / uses_t1);
        #  - how the slicer retracts around head changes, so the printer's
        #    own purge and wipe fit any slicer: the filament the slicer pulls
        #    back before a T line (slicer_out) and pushes in after it, before
        #    printing (slicer_in for a head's first use and for later ones).
        # Read in pieces with short pauses, so the heaters are looked after.
        sd = self.printer.lookup_object('virtual_sdcard', None)
        path = sd.file_path() if sd is not None else None
        res = None
        if path:
            try:
                res = self._scan_tools(path)
            except (IOError, OSError):
                logging.exception("PRINT_TOOLS: cannot read %s", path)
        if res is None:
            res = {'used': [1, 1], 'out': 0., 'first': [0., 0.],
                   'later': 0.}
        used = res['used'] if any(res['used']) else [1, 1]
        sets = [('uses_t0', used[0]), ('uses_t1', used[1]),
                ('slicer_out', res['out']), ('slicer_first0', res['first'][0]),
                ('slicer_first1', res['first'][1]),
                ('slicer_later', res['later'])]
        for name, val in sets:
            self._run("SET_GCODE_VARIABLE MACRO=_IDEX VARIABLE=%s VALUE=%s"
                      % (name, repr(round(float(val), 3))))
        names = [n for n, u in zip(("left", "right"), used) if u]
        msg = "This print uses the %s head%s." % (
            " and ".join(names), "s" if len(names) > 1 else "")
        if all(used):
            msg += (" Slicer at head changes: pulls back %.2f mm, pushes in"
                    " %.2f mm (first use %.2f / %.2f mm)."
                    % (res['out'], res['later'], res['first'][0],
                       res['first'][1]))
        gcmd.respond_info(msg)
    def _scan_tools(self, path):
        word_re = re.compile(br'([A-Za-z])\s*([-+]?[0-9.]+)')
        tool_re = re.compile(br'^\s*T([01])(?![0-9])')
        reactor = self.printer.get_reactor()
        used = [0, 0]
        tool = 0
        relative = False
        seen_tool = [False, False]
        # E-only moves since the last printing move (before a T line), and
        # after a T line until the new head prints
        since_print = 0.
        after_t = None
        first_in = [None, None]
        later_in = []
        outs = []
        trusted = True
        rest = b''
        with open(path, 'rb') as fh:
            while True:
                chunk = fh.read(1 << 18)
                lines = (rest + chunk).split(b'\n')
                rest = lines.pop() if chunk else b''
                for line in lines:
                    line = line.split(b';', 1)[0].strip()
                    if not line:
                        continue
                    m = tool_re.match(line)
                    if m:
                        new = int(m.group(1))
                        if new != tool and seen_tool[tool]:
                            outs.append(-since_print)
                        after_t = [new, 0., seen_tool[new]]
                        tool = new
                        seen_tool[new] = True
                        since_print = 0.
                        continue
                    up = line[:3].upper()
                    if up == b'M83':
                        relative = True
                        continue
                    if up == b'M82':
                        relative = False
                        continue
                    if up[:1] != b'G' or line[1:2] not in b'01' \
                            or line[2:3].isdigit():
                        continue
                    words = dict((k.upper(), v) for k, v in
                                 word_re.findall(line[2:]))
                    if b'E' not in words:
                        continue
                    if not relative:
                        trusted = False
                        continue
                    e = float(words[b'E'])
                    if b'X' in words or b'Y' in words:
                        if e > 0.:
                            used[tool] = 1
                            if after_t is not None:
                                t, d, was_used = after_t
                                if was_used:
                                    later_in.append(d)
                                elif first_in[t] is None:
                                    first_in[t] = d
                                after_t = None
                            since_print = 0.
                        continue
                    if after_t is not None:
                        after_t[1] += e
                    since_print += e
                if not chunk or (all(used) and len(later_in) >= 6
                                 and None not in first_in):
                    break
                reactor.pause(reactor.monotonic() + 0.005)
        def typical(v):
            v = sorted(v)
            return max(0., v[len(v) // 2]) if v else 0.
        if not trusted and not later_in:
            # absolute extrusion: leave the slicer's retraction out
            return {'used': used, 'out': 0., 'first': [0., 0.], 'later': 0.}
        # the very first T0 at the start is not a head change: its moves are
        # the print-start retract/unretract; count only the net amount
        first = [max(0., f or 0.) for f in first_in]
        return {'used': used, 'out': typical(outs), 'first': first,
                'later': typical(later_in)}
def load_config(config):
    return NozzleCalibration(config)
