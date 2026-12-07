/** @file Attach the AVR8js ADC peripheral to resolved SimuLab terminal voltages. */
import { AVRADC, ADCMuxInputType, ADCReference, AvrRuntime, adcConfig } from "../resources/engine.mjs";

const zeroInput = { type: ADCMuxInputType.Constant, voltage: 0 };
const atmega2560Adc = {
  ...adcConfig,
  adcInterrupt: 29 * 2, // AVR8js addresses flash in words; these vectors occupy two words.
  numChannels: 16,
  muxInputMask: 0x3f,
  muxChannels: {
    ...Object.fromEntries(Array.from({ length: 16 }, (_, channel) => [
      channel < 8 ? channel : 32 + channel - 8,
      { type: ADCMuxInputType.SingleEnded, channel },
    ])),
    30: { type: ADCMuxInputType.Constant, voltage: 1.1 },
    31: zeroInput,
  },
  adcReferences: [ADCReference.AREF, ADCReference.AVCC, ADCReference.Internal1V1, ADCReference.Internal2V56],
};

/** @brief Bind voltage sampling and optional desktop peripherals to each new AVR CPU.
 * @param hex Firmware accepted by the existing AVR runtime.
 * @param options Normal AVR runtime options plus analogInput and optional onCpuReady hooks.
 * @details analogInput(timeUs, gpio) returns a pin-to-voltage reader for that conversion.
 * Single-ended inputs use the AVR8js conversion clock, result registers and interrupt.
 * Floating/conflicting inputs or a missing external reference deterministically read zero.
 */
export class DesktopAvrRuntime extends AvrRuntime {
  initialize() {
    super.initialize();
    const { mcu, analogInput, onCpuReady } = this.options;
    const adc = new AVRADC(this.cpu, mcu === "atmega2560" ? atmega2560Adc : adcConfig);
    const convert = adc.onADCRead;
    adc.onADCRead = input => {
      const read = analogInput(this.cpu.cycles / 16, this.readLevels());
      if (adc.referenceVoltageType === ADCReference.AREF) {
        const reference = read("AREF");
        if (!Number.isFinite(reference) || reference < 1 || reference > adc.avcc) {
          convert(zeroInput);
          return;
        }
        adc.aref = reference;
      }
      if (input.type === ADCMuxInputType.SingleEnded) {
        adc.channelValues[input.channel] = read(`A${input.channel}`) ?? 0;
      }
      convert(input);
    };
    onCpuReady?.(this.cpu);
  }
}
