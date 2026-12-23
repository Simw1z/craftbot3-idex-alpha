# Cancel a print while it is still warming up
#
# Klipper runs START_PRINT as one step, so a cancel normally waits until the
# bed and nozzles are hot and the first head is primed (minutes). With this
# module the Cancel button (touch screen, Mainsail, any Moonraker client) ends
# a heating wait of the running print within about a second; the usual
# CANCEL_PRINT macro then runs. Also works for heating waits later in a print.
#
# M190, M109 and TEMPERATURE_WAIT are covered. Moves and homing are never
# interrupted: the print stops at the next heating step instead.
#
# Copyright (C) 2026  Craftbot Klipper project
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging

ENDPOINT = 'pause_resume/cancel'
MSG = "Print cancelled during warm-up"


class CancelWarmup:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.gcode = self.printer.lookup_object('gcode')
        self.requested = False
        self.v_sd = None
        self.gcode.register_command('_CANCEL_BEGIN', self.cmd_CANCEL_BEGIN)
        self.printer.register_event_handler('klippy:connect', self._connect)

    def get_status(self, eventtime):
        return {'cancelling': self.requested}

    def _connect(self):
        # If a future Klipper differs, leave everything as it was: Cancel
        # then works as before, only later.
        try:
            endpoints = self.printer.lookup_object('webhooks')._endpoints
            heaters = self.printer.lookup_object('heaters')
            waits = self.gcode.mux_commands['TEMPERATURE_WAIT'][1]
            wait_heater = heaters._wait_for_temperature
            respond_error = self.gcode._respond_error
            v_sd = self.printer.lookup_object('virtual_sdcard')
            endpoints[ENDPOINT]
        except Exception:
            logging.exception("cancel_warmup: not active")
            return
        self.v_sd = v_sd
        endpoints[ENDPOINT] = self._handle_cancel
        heaters._wait_for_temperature = (
            lambda heater: wait_heater(_Heater(heater, self.check)))
        for name in list(waits):
            waits[name] = self._wrap_wait(waits[name])

        # the stop travels up through the macros as an error; it isn't one,
        # so don't show it as one
        def quiet(msg):
            if msg != MSG:
                respond_error(msg)
        self.gcode._respond_error = quiet

    def _wrap_wait(self, handler):
        def wait(gcmd):
            self.check()
            respond = gcmd.respond_raw

            def checked(msg):       # called once a second while waiting
                self.check()
                respond(msg)
            gcmd.respond_raw = checked
            handler(gcmd)
        return wait

    def check(self):
        if self.requested:
            self.requested = False
            self.gcode.respond_info(MSG)
            raise self.gcode.error(MSG)

    def _handle_cancel(self, web_request):
        # only while a file is running (a cancelled one is closed already);
        # otherwise nothing holds the cancel up
        self.requested = (self.v_sd.is_active()
                          and self.v_sd.file_path() is not None)
        try:
            self.gcode.run_script("_CANCEL_BEGIN\nCANCEL_PRINT")
        finally:
            self.requested = False

    def cmd_CANCEL_BEGIN(self, gcmd):
        # CANCEL_PRINT has its turn now: heating waits in it work normally
        self.requested = False


class _Heater:
    # stands in for the heater while Klipper waits for it
    def __init__(self, heater, check):
        self._heater = heater
        self._check = check

    def check_busy(self, eventtime):
        self._check()
        return self._heater.check_busy(eventtime)

    def __getattr__(self, name):
        return getattr(self._heater, name)


def load_config(config):
    return CancelWarmup(config)
