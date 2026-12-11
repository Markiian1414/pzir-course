#ifndef INC_DS18B20_H_
#define INC_DS18B20_H_

#include "main.h"
#include <stdint.h>

typedef enum {
    DS_OK = 0,
    DS_ERR_NO_PRESENCE = 1, // Датчик не відповів (відійшов провід або немає підтяжки)
    DS_ERR_TIMEOUT = 2,     // Датчик завис під час вимірювання
    DS_ERR_CRC = 3          // Помилка контрольної суми (перешкоди на лінії)
} ds_status_t;

void ds18b20_init(void);
ds_status_t ds18b20_measure(int32_t *temp_c100);

#endif /* INC_DS18B20_H_ */
