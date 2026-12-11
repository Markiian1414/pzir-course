#include "ds18b20.h"
#include "tim.h"

// Мікросекундна затримка на базі TIM2
static void delay_us(uint32_t us) {
    __HAL_TIM_SET_COUNTER(&htim2, 0);
    while (__HAL_TIM_GET_COUNTER(&htim2) < us);
}

// Скидання шини та перевірка наявності датчика (Reset & Presence)
static ds_status_t ds_reset(void) {
    uint8_t presence = 0; //наявність датчика

    HAL_GPIO_WritePin(DS18B20_DATA_GPIO_Port, DS18B20_DATA_Pin, GPIO_PIN_RESET);
    delay_us(480);
    HAL_GPIO_WritePin(DS18B20_DATA_GPIO_Port, DS18B20_DATA_Pin, GPIO_PIN_SET);
    delay_us(70);

    // Якщо датчик живий, він притягне лінію до нуля (GPIO_PIN_RESET)
    if (HAL_GPIO_ReadPin(DS18B20_DATA_GPIO_Port, DS18B20_DATA_Pin) == GPIO_PIN_RESET) {
        presence = 1;
    }
    delay_us(410);

    return presence ? DS_OK : DS_ERR_NO_PRESENCE;
}

// Запис 1 біта
static void ds_write_bit(uint8_t bit) {
    __disable_irq(); // Захищаємо таймінги від переривань
    HAL_GPIO_WritePin(DS18B20_DATA_GPIO_Port, DS18B20_DATA_Pin, GPIO_PIN_RESET);
    if (bit) {
        delay_us(2);
        HAL_GPIO_WritePin(DS18B20_DATA_GPIO_Port, DS18B20_DATA_Pin, GPIO_PIN_SET);
        delay_us(60);
    } else {
        delay_us(60);
        HAL_GPIO_WritePin(DS18B20_DATA_GPIO_Port, DS18B20_DATA_Pin, GPIO_PIN_SET);
        delay_us(2);
    }
    __enable_irq();
}

// Читання 1 біта
static uint8_t ds_read_bit(void) {
    uint8_t bit = 0;
    __disable_irq();
    HAL_GPIO_WritePin(DS18B20_DATA_GPIO_Port, DS18B20_DATA_Pin, GPIO_PIN_RESET);
    delay_us(2);
    HAL_GPIO_WritePin(DS18B20_DATA_GPIO_Port, DS18B20_DATA_Pin, GPIO_PIN_SET);
    delay_us(10); // Читаємо лінію на ~12 мкс від початку слоту

    if (HAL_GPIO_ReadPin(DS18B20_DATA_GPIO_Port, DS18B20_DATA_Pin) == GPIO_PIN_SET) {
        bit = 1;
    }
    delay_us(50);
    __enable_irq();
    return bit;
}

static void ds_write_byte(uint8_t byte) {
    for (uint8_t i = 0; i < 8; i++) {
        ds_write_bit((byte >> i) & 0x01);
    }
}

static uint8_t ds_read_byte(void) {
    uint8_t byte = 0;
    for (uint8_t i = 0; i < 8; i++) {
        if (ds_read_bit()) {
            byte |= (1 << i);
        }
    }
    return byte;
}

// Розрахунок контрольної суми CRC-8 (поліном 0x8C)
static uint8_t ds_crc8(const uint8_t *data, uint8_t len) {
    uint8_t crc = 0;
    while (len--) {
        uint8_t inbyte = *data++;
        for (uint8_t i = 8; i; i--) {
            uint8_t mix = (crc ^ inbyte) & 0x01;
            crc >>= 1;
            if (mix) crc ^= 0x8C;
            inbyte >>= 1;
        }
    }
    return crc;
}

// --- Публічні функції ---

void ds18b20_init(void) {
    HAL_TIM_Base_Start(&htim2);
    HAL_GPIO_WritePin(DS18B20_DATA_GPIO_Port, DS18B20_DATA_Pin, GPIO_PIN_SET);
}

ds_status_t ds18b20_measure(int32_t *temp_c100) {
    uint8_t scratchpad[9];

    // 1. Запуск перетворення температури
    if (ds_reset() != DS_OK) return DS_ERR_NO_PRESENCE;
    ds_write_byte(0xCC); // Skip ROM (один датчик на лінії)
    ds_write_byte(0x44); // Convert T

    // 2. Очікування завершення (датчик тримає 0, поки міряє; як закінчить — віддасть 1)
    uint32_t start_tick = HAL_GetTick();
    while (ds_read_bit() == 0) {
        if ((HAL_GetTick() - start_tick) > 800) {
            return DS_ERR_TIMEOUT; // Зазвичай займає до 750 мс
        }
    }

    // 3. Зчитування 9 байтів пам'яті датчика
    if (ds_reset() != DS_OK) return DS_ERR_NO_PRESENCE;
    ds_write_byte(0xCC); // Skip ROM
    ds_write_byte(0xBE); // Read Scratchpad

    for (uint8_t i = 0; i < 9; i++) {
        scratchpad[i] = ds_read_byte();
    }

    // 4. Перевірка контрольної суми
    if (ds_crc8(scratchpad, 8) != scratchpad[8]) {
        return DS_ERR_CRC;
    }

    // 5. Перетворення у соті частки градуса (наприклад, 2456 = 24.56 °C)
    int16_t raw = (int16_t)((scratchpad[1] << 8) | scratchpad[0]);
    *temp_c100 = ((int32_t)raw * 100) / 16;

    return DS_OK;
}
