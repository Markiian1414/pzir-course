/* USER CODE BEGIN Header */
/**
  ******************************************************************************
  * @file           : main.c
  * @brief          : Main program body
  ******************************************************************************
  * @attention
  *
  * Copyright (c) 2026 STMicroelectronics.
  * All rights reserved.
  *
  * This software is licensed under terms that can be found in the LICENSE file
  * in the root directory of this software component.
  * If no LICENSE file comes with this software, it is provided AS-IS.
  *
  ******************************************************************************
  */
/* USER CODE END Header */
/* Includes ------------------------------------------------------------------*/
#include "main.h"
#include "stm32f4xx_hal.h"
#include "stm32f4xx_hal_gpio.h"
#include "stm32f4xx_hal_uart.h"
#include "tim.h"
#include "usart.h"
#include "usb_device.h"
#include "gpio.h"

/* Private includes ----------------------------------------------------------*/
/* USER CODE BEGIN Includes */
#include "ds18b20.h"
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/_types.h>
/* USER CODE END Includes */

/* Private typedef -----------------------------------------------------------*/
/* USER CODE BEGIN PTD */

/* USER CODE END PTD */

/* Private define ------------------------------------------------------------*/
/* USER CODE BEGIN PD */
#define RX_BUF_SIZE 48
/* USER CODE END PD */

/* Private macro -------------------------------------------------------------*/
/* USER CODE BEGIN PM */

/* USER CODE END PM */

/* Private variables ---------------------------------------------------------*/

/* USER CODE BEGIN PV */
  char rx_buf[RX_BUF_SIZE];
  volatile uint8_t rx_flag = 0;
  volatile uint8_t rx_index = 0;
  uint8_t rx_byte = 0;
  volatile uint8_t rx_overflow = 0;

  uint32_t last_cmd_id = 0;
  uint8_t has_last_cmd = 0;

/* USER CODE END PV */

/* Private function prototypes -----------------------------------------------*/
void SystemClock_Config(void);
/* USER CODE BEGIN PFP */

/* USER CODE END PFP */

/* Private user code ---------------------------------------------------------*/
/* USER CODE BEGIN 0 */

/* USER CODE END 0 */

/**
  * @brief  The application entry point.
  * @retval int
  */
int main(void)
{

  /* USER CODE BEGIN 1 */

  /* USER CODE END 1 */

  /* MCU Configuration--------------------------------------------------------*/

  /* Reset of all peripherals, Initializes the Flash interface and the Systick. */
  HAL_Init();

  /* USER CODE BEGIN Init */

  /* USER CODE END Init */

  /* Configure the system clock */
  SystemClock_Config();

  /* USER CODE BEGIN SysInit */

  /* USER CODE END SysInit */

  /* Initialize all configured peripherals */
  MX_GPIO_Init();
  MX_USB_DEVICE_Init();
  MX_USART1_UART_Init();
  MX_TIM2_Init();
  /* USER CODE BEGIN 2 */

  ds18b20_init(); // DS18B20 Initialization
  
  uint32_t last_send = 0;
  uint32_t seq = 0;

  HAL_UART_Receive_IT(&huart1, &rx_byte, 1);

  int32_t temp_c100 = 0; // Температура в Цельціях * 100
  char tx_buf[64];
  
  /* USER CODE END 2 */

  /* Infinite loop */
  /* USER CODE BEGIN WHILE */
  while (1)
  {
    /* USER CODE END WHILE */

    /* USER CODE BEGIN 3 */ 
    if (rx_flag) {
      uint8_t valid = 0;
      uint32_t parsed_id = 0;
      uint8_t parsed_state = 0;

      // 1. Перевіряємо "C,"
      if (rx_buf[0] == 'C' && rx_buf[1] == ',') {
        uint16_t i = 2;
        uint8_t digits_count = 0;
        uint8_t id_ok = 1;

        // 2. Читаємо цифри до другої коми
        while (rx_buf[i] != '\0' && rx_buf[i] != ',') {
          char c = rx_buf[i];
          if (c >= '0' && c <= '9') {
            uint8_t digit = (uint8_t)(c - '0');
            digits_count++;

            // Перевірка довжини (1..24) та переповнення uint32_t
            if (digits_count > 24 || parsed_id > (UINT32_MAX - digit) / 10U) {
              id_ok = 0;
              break;
            }
            parsed_id = parsed_id * 10U + digit;
          } else {
            id_ok = 0;
            break;
          }
          i++;
        }

        // 3. Перевіряємо другу кому, один символ (0 або 1) та кінець рядка
        if (id_ok && digits_count >= 1 && rx_buf[i] == ',') {
          char s = rx_buf[i + 1];
          char end1 = rx_buf[i + 2];
          char end2 = rx_buf[i + 3];

          if ((s == '0' || s == '1') &&
              (end1 == '\0' || (end1 == '\r' && end2 == '\0'))) {
            parsed_state = (uint8_t)(s - '0');
            valid = 1;
          }
        }
      }

      // 4. Виконання команди та перевірка на дублікат ID
      if (valid) {
        if (!has_last_cmd || parsed_id != last_cmd_id) {
          if (parsed_state == 1) {
            HAL_GPIO_WritePin(LED_GPIO_Port, LED_Pin, GPIO_PIN_RESET); // Вкл PC13
          } else {
            HAL_GPIO_WritePin(LED_GPIO_Port, LED_Pin, GPIO_PIN_SET);   // Викл PC13
          }
          last_cmd_id = parsed_id;
          has_last_cmd = 1;
        }

        // ACK відправляємо завжди (і для нової, і для повторної команди)
        int len = snprintf(tx_buf, sizeof(tx_buf), "A,%lu,applied\r\n", parsed_id);
        if (len > 0) {
          HAL_UART_Transmit(&huart1, (uint8_t*)tx_buf, len, 100);
        }
      }

      rx_flag = 0;
    }

    if ((HAL_GetTick() - last_send) >= 2000U){ // Перевірка кожні 2сек
      last_send = HAL_GetTick();

      ds_status_t status = ds18b20_measure(&temp_c100);

      if (status == DS_OK) {
        int len = snprintf(tx_buf, sizeof(tx_buf), "S,%lu,%ld\r\n", seq, temp_c100);
        if(len > 0){HAL_UART_Transmit(&huart1, (uint8_t*)tx_buf, len, 100);}

      } else {
        int len = snprintf(tx_buf, sizeof(tx_buf), "E,%lu,%d\r\n", seq, status);
        if(len > 0){HAL_UART_Transmit(&huart1, (uint8_t*)tx_buf, len, 100);}
        
      }
      seq++; //Збільшення лічильника пакетів

    }


  }
  /* USER CODE END 3 */
}

/**
  * @brief System Clock Configuration
  * @retval None
  */
void SystemClock_Config(void)
{
  RCC_OscInitTypeDef RCC_OscInitStruct = {0};
  RCC_ClkInitTypeDef RCC_ClkInitStruct = {0};

  /** Configure the main internal regulator output voltage
  */
  __HAL_RCC_PWR_CLK_ENABLE();
  __HAL_PWR_VOLTAGESCALING_CONFIG(PWR_REGULATOR_VOLTAGE_SCALE1);

  /** Initializes the RCC Oscillators according to the specified parameters
  * in the RCC_OscInitTypeDef structure.
  */
  RCC_OscInitStruct.OscillatorType = RCC_OSCILLATORTYPE_HSE;
  RCC_OscInitStruct.HSEState = RCC_HSE_ON;
  RCC_OscInitStruct.PLL.PLLState = RCC_PLL_ON;
  RCC_OscInitStruct.PLL.PLLSource = RCC_PLLSOURCE_HSE;
  RCC_OscInitStruct.PLL.PLLM = 4;
  RCC_OscInitStruct.PLL.PLLN = 192;
  RCC_OscInitStruct.PLL.PLLP = RCC_PLLP_DIV4;
  RCC_OscInitStruct.PLL.PLLQ = 8;
  if (HAL_RCC_OscConfig(&RCC_OscInitStruct) != HAL_OK)
  {
    Error_Handler();
  }

  /** Initializes the CPU, AHB and APB buses clocks
  */
  RCC_ClkInitStruct.ClockType = RCC_CLOCKTYPE_HCLK|RCC_CLOCKTYPE_SYSCLK
                              |RCC_CLOCKTYPE_PCLK1|RCC_CLOCKTYPE_PCLK2;
  RCC_ClkInitStruct.SYSCLKSource = RCC_SYSCLKSOURCE_PLLCLK;
  RCC_ClkInitStruct.AHBCLKDivider = RCC_SYSCLK_DIV1;
  RCC_ClkInitStruct.APB1CLKDivider = RCC_HCLK_DIV2;
  RCC_ClkInitStruct.APB2CLKDivider = RCC_HCLK_DIV1;

  if (HAL_RCC_ClockConfig(&RCC_ClkInitStruct, FLASH_LATENCY_3) != HAL_OK)
  {
    Error_Handler();
  }
}

/* USER CODE BEGIN 4 */
void HAL_UART_RxCpltCallback(UART_HandleTypeDef *huart) {
  if (huart->Instance == USART1) {
    if (!rx_flag) {
      if (rx_byte == '\n') {
        if (!rx_overflow) {
          rx_buf[rx_index] = '\0';
          rx_flag = 1;
        }
        rx_index = 0;
        rx_overflow = 0;
      } else if (!rx_overflow) {
        if (rx_index < RX_BUF_SIZE - 1) {
          rx_buf[rx_index++] = (char)rx_byte;
        } else {
          rx_overflow = 1; // Вмикаємо стан "відкидаю все до \n"
        }
      }
    }
    HAL_UART_Receive_IT(&huart1, (uint8_t*)&rx_byte, 1);
  }
}

void HAL_UART_ErrorCallback(UART_HandleTypeDef *huart){
  if(huart->Instance == USART1){
    rx_index = 0;
    rx_overflow = 0;
    rx_flag = 0;
    HAL_UART_Receive_IT(&huart1, &rx_byte, 1);
  }
}
/* USER CODE END 4 */

/**
  * @brief  This function is executed in case of error occurrence.
  * @retval None
  */
void Error_Handler(void)
{
  /* USER CODE BEGIN Error_Handler_Debug */
  /* User can add his own implementation to report the HAL error return state */
  __disable_irq();
  while (1)
  {
  }
  /* USER CODE END Error_Handler_Debug */
}
#ifdef USE_FULL_ASSERT
/**
  * @brief  Reports the name of the source file and the source line number
  *         where the assert_param error has occurred.
  * @param  file: pointer to the source file name
  * @param  line: assert_param error line source number
  * @retval None
  */
void assert_failed(uint8_t *file, uint32_t line)
{
  /* USER CODE BEGIN 6 */
  /* User can add his own implementation to report the file name and line number,
     ex: printf("Wrong parameters value: file %s on line %d\r\n", file, line) */
  /* USER CODE END 6 */
}
#endif /* USE_FULL_ASSERT */
