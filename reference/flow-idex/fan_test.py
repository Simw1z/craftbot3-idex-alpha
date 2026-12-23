# Fan tests for the Craftbot Flow IDEX
#
# HOTEND_FAN_TEST FAN=hotend0 [SECONDS=5]
#   Runs a hot end fan (a heater_fan, normally switched by the nozzle
#   temperature only) at its full speed for a few seconds, then hands it back
#   to the automatic control. It can only switch a fan ON: while the nozzle is
#   hot the fan keeps running as usual.
#
# Dome fan check
#   The dome fan has a speed sensor (tachometer). Each time Klipper starts,
#   the dome fan runs for a moment; if the sensor sees it turn, the dome is
#   connected. printer["fan_test"].dome_fan is then True, else False (None
#   while checking, or when the dome fan has no tachometer_pin). The touch
#   screen shows the dome fan only when it is True. DOME_FAN_CHECK repeats it.
#
# Copyright (C) 2026  Craftbot Klipper project
# This file may be distributed under the terms of the GNU GPLv3 license.

DOME = 'fan_generic dome'
SPIN_TIME = 3.          # seconds the dome fan runs for the check
MIN_RPM = 100.


class FanTest:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object('gcode')
        self.tests = {}         # heater_fan name -> (saved heater_temp, timer)
        self.dome_fan = None
        self.dome_check = config.getboolean('dome_check', True)
        self.printer.register_event_handler('klippy:ready', self._ready)
        self.gcode.register_command(
            'HOTEND_FAN_TEST', self.cmd_HOTEND_FAN_TEST,
            desc="Run a hot end fan at full speed for a few seconds "
                 "(FAN=hotend0 or hotend1)")
        self.gcode.register_command(
            'DOME_FAN_CHECK', self.cmd_DOME_FAN_CHECK,
            desc="Check whether the dome fan is connected")

    def get_status(self, eventtime):
        return {'dome_fan': self.dome_fan,
                'testing': sorted(self.tests)}

    # ---- hot end fans ----
    def cmd_HOTEND_FAN_TEST(self, gcmd):
        name = gcmd.get('FAN')
        secs = gcmd.get_float('SECONDS', 5., minval=1., maxval=30.)
        hf = self.printer.lookup_object('heater_fan ' + name, None)
        if hf is None:
            raise gcmd.error("HOTEND_FAN_TEST: no heater_fan '%s'" % (name,))
        when = self.reactor.monotonic() + secs
        if name in self.tests:
            self.reactor.update_timer(self.tests[name][1], when)
            return
        saved = hf.heater_temp
        # the heater_fan turns on when a nozzle is above heater_temp, so this
        # makes it run at its normal full speed within a second
        hf.heater_temp = -1000.

        def restore(eventtime):
            hf.heater_temp = saved
            self.tests.pop(name, None)
            return self.reactor.NEVER
        self.tests[name] = (saved, self.reactor.register_timer(restore, when))

    # ---- dome fan ----
    def _dome(self):
        obj = self.printer.lookup_object(DOME, None)
        if obj is None or getattr(obj.fan, 'tachometer', None) is None:
            return None
        if getattr(obj.fan.tachometer, '_freq_counter', None) is None:
            return None
        return obj

    def _ready(self):
        if self.dome_check:
            self._start_dome_check()

    def _start_dome_check(self):
        obj = self._dome()
        if obj is None:
            self.dome_fan = None
            return False
        self.dome_fan = None
        obj.fan.set_speed(1.)
        self.reactor.register_timer(self._dome_result,
                                    self.reactor.monotonic() + SPIN_TIME)
        return True

    def _dome_result(self, eventtime):
        obj = self._dome()
        rpm = obj.fan.get_status(eventtime)['rpm'] or 0.
        self.dome_fan = rpm >= MIN_RPM
        obj.fan.set_speed(0.)
        self.gcode.respond_info("Dome fan %s (%.0f rpm)" % (
            "connected" if self.dome_fan else "not connected", rpm))
        return self.reactor.NEVER

    def cmd_DOME_FAN_CHECK(self, gcmd):
        if not self._start_dome_check():
            raise gcmd.error("The dome fan has no speed sensor configured")
        gcmd.respond_info("Checking the dome fan (%.0f s)" % (SPIN_TIME,))


def load_config(config):
    return FanTest(config)
