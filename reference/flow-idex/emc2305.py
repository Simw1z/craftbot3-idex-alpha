# Support for the SMSC/Microchip EMC2305 (EMC2301/2/3) I2C PWM fan controller
#
# Used on the Craftbot "Pr3Dator" Flow mainboard to drive the hotend and
# part cooling fans. Each channel is exposed as a normal Klipper pwm pin:
#
#   [emc2305 headfans]
#   i2c_address: 77
#   i2c_mcu: mcu
#   i2c_bus: twihs0
#
#   [heater_fan hotend]
#   pin: emc2305_headfans:PWM_4
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import pins
from . import bus

REG_CONFIG = 0x20           # bit7 alert mask, bit6 SMBus timeout disable
REG_PWM_POLARITY = 0x2A     # 1 = inverted
REG_PWM_OUTPUT = 0x2B       # 1 = push-pull, 0 = open drain
REG_PWM_BASE_45 = 0x2C      # base frequency, fans 4 and 5
REG_PWM_BASE_123 = 0x2D     # base frequency, fans 1 to 3
REG_FAN_SETTING = 0x30      # + 0x10 * channel
REG_PWM_DIVIDE = 0x31       # + 0x10 * channel
REG_FAN_CONFIG1 = 0x32      # + 0x10 * channel, bit7 = closed loop rpm mode
NUM_CHANNELS = 5

class EMC2305:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.name = config.get_name().split()[-1]
        self.i2c = bus.MCU_I2C_from_config(config, default_addr=0x4d,
                                           default_speed=100000)
        self.mcu = self.i2c.get_mcu()
        self.last_clock = 0
        self.start_values = [0] * NUM_CHANNELS
        self.push_pull = config.getint('push_pull_mask', 0x1f,
                                       minval=0, maxval=0x1f)
        self.base_45 = config.getint('pwm_base_45', 0, minval=0, maxval=15)
        self.base_123 = config.getint('pwm_base_123', 0, minval=0, maxval=63)
        self.divide = [config.getint('pwm_divide_%d' % i, 1,
                                     minval=1, maxval=255)
                       for i in range(NUM_CHANNELS)]
        ppins = self.printer.lookup_object('pins')
        ppins.register_chip('emc2305_' + self.name, self)
        self.printer.register_event_handler('klippy:connect',
                                            self._handle_connect)
    def _handle_connect(self):
        # These writes are acknowledged: a missing chip is an error, as
        # without it the hotend cooling fans can not run.
        w = self.i2c.i2c_write
        w([REG_CONFIG, 0xC0])
        w([REG_PWM_POLARITY, 0x00])
        w([REG_PWM_OUTPUT, self.push_pull])
        w([REG_PWM_BASE_45, self.base_45])
        w([REG_PWM_BASE_123, self.base_123])
        for ch in range(NUM_CHANNELS):
            w([REG_FAN_CONFIG1 + 0x10 * ch, 0x2B])  # direct setting mode
            w([REG_PWM_DIVIDE + 0x10 * ch, self.divide[ch]])
            w([REG_FAN_SETTING + 0x10 * ch, self.start_values[ch]])
        # From here on only scheduled writes are sent: watch their results.
        self.mcu.register_serial_response(
            self._handle_status,
            "i2c_response oid=%c i2c_bus_status=%c response=%*s",
            self.i2c.get_oid())
    def _handle_status(self, params):
        # Called from the serial thread
        status = params['i2c_bus_status']
        if status == "SUCCESS":
            return
        msg = ("Fan controller '%s' does not respond (%s): heaters are"
               " switched off" % (self.name, status))
        self.printer.get_reactor().register_async_callback(
            (lambda e: self.printer.invoke_shutdown(msg)))
    def setup_pin(self, pin_type, pin_params):
        pin = pin_params['pin']
        if pin_type != 'pwm' or not pin.startswith('PWM_'):
            raise pins.error("emc2305 only provides pwm pins PWM_0 to PWM_4")
        try:
            channel = int(pin[4:])
        except ValueError:
            channel = -1
        if not 0 <= channel < NUM_CHANNELS:
            raise pins.error("Invalid emc2305 pin '%s'" % (pin,))
        return EMC2305_pwm(self, channel, pin_params['invert'])
    def set_channel(self, print_time, channel, level):
        clock = self.mcu.print_time_to_clock(print_time)
        # i2c_write_noack() only works for "async_write_only" devices, and
        # those can not check the setup writes. So send the command directly.
        data = [REG_FAN_SETTING + 0x10 * channel, level]
        self.i2c.i2c_write_only_cmd.send(
            [self.i2c.get_oid(), data, 0],
            minclock=self.last_clock, reqclock=clock)
        self.last_clock = clock

class EMC2305_pwm:
    def __init__(self, chip, channel, invert):
        self.chip = chip
        self.channel = channel
        self.invert = invert
        self.mcu = chip.mcu
        self.max_duration = 2.
        self.mcu.register_config_callback(self._build_config)
    def _build_config(self):
        if self.max_duration:
            raise pins.error("emc2305 pins are not suitable for heaters")
    def get_mcu(self):
        return self.mcu
    def setup_max_duration(self, max_duration):
        self.max_duration = max_duration
    def setup_cycle_time(self, cycle_time, hardware_pwm=False):
        pass # PWM frequency is set by the chip registers
    def _level(self, value):
        value = max(0., min(1., value))
        if self.invert:
            value = 1. - value
        return int(value * 255. + .5)
    def setup_start_value(self, start_value, shutdown_value):
        # The chip keeps its last setting on an mcu shutdown, so a hotend
        # fan that was running continues to run. A shutdown value can not
        # be honoured here as the mcu does not send i2c during shutdown.
        self.chip.start_values[self.channel] = self._level(start_value)
    def next_aligned_print_time(self, print_time, allow_early=0.):
        return print_time
    def set_pwm(self, print_time, value):
        self.chip.set_channel(print_time, self.channel, self._level(value))

def load_config_prefix(config):
    return EMC2305(config)
