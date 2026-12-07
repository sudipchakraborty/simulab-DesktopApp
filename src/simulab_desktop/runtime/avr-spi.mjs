/** @file AVR8js hardware SPI bridge for the native SDHC and HUB12 models. */
import { AVRSPI, spiConfig } from "../resources/engine.mjs";

/** @brief Attach to a fresh AVR CPU and dispatch compatible master transfers at the selected clock rate.
 * @param cpu AVR8js CPU owned by the AVR runtime.
 * @param target Controller target.
 * @param exchange Callback accepting one mode-0, MSB-first candidate transfer.
 * @param observe Optional callback receiving the completed byte and compatibility flag.
 */
export function attachAvrSpi(cpu, target, exchange, observe) {
  const config = target === "mega2560" ? { ...spiConfig, spiInterrupt: 0x30 } : spiConfig;
  const spi = new AVRSPI(cpu, config, 16_000_000);
  spi.onByte = value => {
    const accepted = spi.isMaster && spi.spiMode === 0 && spi.dataOrder === "msbFirst";
    cpu.addClockEvent(() => {
      const received = accepted ? exchange(value) : 255;
      spi.completeTransfer(received);
      observe?.({ timeUs: cpu.cycles / 16, tx: value, rx: received, accepted });
    }, spi.transferCycles);
  };
}
