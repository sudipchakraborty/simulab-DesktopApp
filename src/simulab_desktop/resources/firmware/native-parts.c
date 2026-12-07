/* ATmega328P firmware exercising HD44780 4-bit GPIO and native AVR TWI. */
#include <avr/io.h>
#include <stdbool.h>
#include <stdint.h>
#include <util/delay.h>
#include <util/twi.h>

#ifdef TEST_LCD
/* RS=D8, E=D9, RW=D10. DB4..7 connect Uno D4..7. D13 signals readback. */
static void nibble(uint8_t value)
{
    PORTD = value << 4;
    PORTB |= _BV(PB1);
    _delay_us(2);
    PORTB &= ~_BV(PB1);
    _delay_us(2);
}

static void lcd_write(uint8_t value, bool data)
{
    PORTB = data ? _BV(PB0) : 0;
    nibble(value >> 4);
    nibble(value & 15);
    _delay_us(50);
}

static uint8_t lcd_read_nibble(void)
{
    PORTB |= _BV(PB1);
    _delay_us(2);
    uint8_t value = PIND >> 4;
    PORTB &= ~_BV(PB1);
    _delay_us(2);
    return value;
}

int main(void)
{
    DDRB = _BV(PB0) | _BV(PB1) | _BV(PB2) | _BV(PB5);
    DDRD = 0xf0;
    _delay_ms(50);
    nibble(3);
    _delay_ms(5);
    nibble(3);
    _delay_us(150);
    nibble(3);
    _delay_us(150);
    nibble(2);
    _delay_us(150);
    lcd_write(0x28, false);
    lcd_write(0x0c, false);
    lcd_write(0x06, false);
    lcd_write(0x01, false);
    _delay_ms(2);
    const uint8_t rows[] = {0x80, 0xc0, 0x90, 0xd0};
    const char *const text[] = {"AVR LCD", "ROW TWO", "ROW THREE", "ROW FOUR"};
    for (uint8_t row = 0; row < 4; ++row) {
        lcd_write(rows[row], false);
        for (const char *letter = text[row]; *letter; ++letter)
            lcd_write((uint8_t)*letter, true);
    }
    lcd_write(0x80, false);
    PORTD = 0;
    DDRD = 0;
    PORTB = _BV(PB0) | _BV(PB2);
    uint8_t value = lcd_read_nibble() << 4;
    value |= lcd_read_nibble();
    if (value == 'A') PORTB |= _BV(PB5);
    for (;;) {}
}
#else
/* Powered DS1307 at 0x68 and PCF8574T strapped to 0x25. D2 pulls P0 low.
 * D7 confirms RTC checks. D8 confirms PCF8574T checks. D13 confirms both. */
static uint8_t twi(uint8_t command)
{
    TWCR = _BV(TWINT) | _BV(TWEN) | command;
    while (!(TWCR & _BV(TWINT))) {}
    return TW_STATUS;
}

static bool address(uint8_t device, bool read)
{
    uint8_t status = twi(_BV(TWSTA));
    if (status != TW_START && status != TW_REP_START) return false;
    TWDR = (device << 1) | read;
    return twi(0) == (read ? TW_MR_SLA_ACK : TW_MT_SLA_ACK);
}

static void stop(void)
{
    TWCR = _BV(TWINT) | _BV(TWEN) | _BV(TWSTO);
    _delay_us(10);
}

static bool transmit(uint8_t value)
{
    TWDR = value;
    return twi(0) == TW_MT_DATA_ACK;
}

static uint8_t receive(bool ack)
{
    return twi(ack ? _BV(TWEA) : 0) == (ack ? TW_MR_DATA_ACK : TW_MR_DATA_NACK) ? TWDR : 0x00;
}

static bool rtc(void)
{
    bool ok = address(0x68, false) && transmit(0) && transmit(0xd6) && transmit(0x34) && transmit(0x12);
    stop();
    ok = ok && address(0x68, false) && transmit(0x3f) && transmit(0x5a);
    stop();
    ok = ok && address(0x68, false) && transmit(0x3f) && address(0x68, true);
    uint8_t ram = receive(true);
    uint8_t second = receive(true);
    uint8_t minute = receive(true);
    uint8_t hour = receive(false);
    stop();
    return ok && ram == 0x5a && second == 0xd6 && minute == 0x34 && hour == 0x12;
}

static bool pcf(void)
{
    bool ok = !address(0x24, false);
    stop();
    ok = ok && address(0x25, true);
    uint8_t initial = receive(false);
    stop();
    DDRD |= _BV(PD2);
    ok = ok && address(0x25, true);
    uint8_t grounded = receive(false);
    stop();
    DDRD &= ~_BV(PD2);
    ok = ok && address(0x25, false) && transmit(0xfd);
    stop();
    ok = ok && address(0x25, true);
    uint8_t latched = receive(false);
    stop();
    return ok && initial == 0xff && grounded == 0xfe && latched == 0xfd;
}

int main(void)
{
    DDRB = _BV(PB0) | _BV(PB5);
    DDRD = _BV(PD7);
    TWBR = 72;
    TWCR = _BV(TWEN);
    const bool rtc_ok = rtc();
    if (rtc_ok) PORTD |= _BV(PD7);
    const bool pcf_ok = pcf();
    if (pcf_ok) PORTB |= _BV(PB0);
    if (rtc_ok && pcf_ok) PORTB |= _BV(PB5);
    for (;;) {}
}
#endif
