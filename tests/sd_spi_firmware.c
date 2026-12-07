/** @file ATmega328P hardware SPI firmware used to verify an SDHC read/write round trip. */
#include <avr/io.h>
#include <stdint.h>

static uint8_t transfer(uint8_t byte) {
    SPDR = byte;
    while (!(SPSR & _BV(SPIF))) {}
    return SPDR;
}

static uint8_t command(uint8_t cmd, uint32_t argument, uint8_t crc) {
    transfer(0x40 | cmd);
    for (int8_t shift = 24; shift >= 0; shift -= 8) {
        transfer(argument >> shift);
    }
    transfer(crc);
    for (uint8_t trial = 0; trial < 10; trial++) {
        const uint8_t response = transfer(0xff);
        if (!(response & 0x80)) {
            return response;
        }
    }
    return 0xff;
}

static uint8_t exercise_card(void) {
    if (command(0, 0, 0x95) != 1 || command(8, 0x1aa, 0x87) != 1) {
        return 1;
    }
    transfer(0xff);
    transfer(0xff);
    if (transfer(0xff) != 1 || transfer(0xff) != 0xaa) {
        return 2;
    }
    if (command(55, 0, 1) != 1 || command(41, 0x40000000, 1) != 0) {
        return 3;
    }
    if (command(24, 7, 1) != 0) {
        return 4;
    }
    transfer(0xfe);
    for (uint16_t i = 0; i < 512; i++) {
        transfer((uint8_t)i ^ 0x6d);
    }
    transfer(0xff);
    transfer(0xff);
    if ((transfer(0xff) & 0x1f) != 5) {
        return 5;
    }
    while (transfer(0xff) == 0) {}
    if (command(17, 7, 1) != 0 || transfer(0xff) != 0xff || transfer(0xff) != 0xfe) {
        return 6;
    }
    for (uint16_t i = 0; i < 512; i++) {
        if (transfer(0xff) != ((uint8_t)i ^ 0x6d)) {
            return 7;
        }
    }
    transfer(0xff);
    transfer(0xff);
    return 0;
}

int main(void) {
    DDRB = _BV(DDB2) | _BV(DDB3) | _BV(DDB5);
    PORTB = _BV(PORTB2);
    SPCR = _BV(SPE) | _BV(MSTR);
    transfer(0xff);
    PORTB = 0;
    const uint8_t result = exercise_card();
    PORTB = _BV(PORTB2);
    const uint8_t inactive = transfer(0xff);
    DDRD = 0xff;
    PORTD = (inactive == 0xff ? 0x80 : 0x40) | result;
    while (1) {}
}
