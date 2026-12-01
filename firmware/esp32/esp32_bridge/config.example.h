/* Copy this file to config.h (same folder) and fill in your Wi-Fi and MQTT credentials.
 * config.h is gitignored so real credentials are never committed. */
#ifndef CONFIG_H
#define CONFIG_H

/* ---- Wi-Fi (Use a 2.4 GHz phone hotspot or WPA2-Personal network; avoid eduroam) ---- */
#define WIFI_SSID     "YOUR_WIFI_SSID"
#define WIFI_PASSWORD "YOUR_WIFI_PASSWORD"

/* ---- Cloud MQTT Broker (EMQX Cloud Serverless / HiveMQ Cloud) ---- */
#define MQTT_HOST     "your-broker.ala.asia-southeast1.emqxsl.com"
#define MQTT_PORT     8883
#define MQTT_USERNAME "YOUR_MQTT_USERNAME"
#define MQTT_PASSWORD "YOUR_MQTT_PASSWORD"
#define MQTT_USE_TLS  1

/* ---- MQTT Topics (must match backend/.env) ---- */
#define MQTT_TOPIC_EVENTS "wand/events"
#define MQTT_TOPIC_CMD    "wand/cmd"
#define MQTT_TOPIC_STATUS "wand/status"

/* ---- UART link to STM32 Nucleo-F411RE (115200 8N1, 3.3V logic) ----
 * Wiring (cross TX/RX + share GND):
 *   ESP32 TX (GPIO 17) -> STM32 RX (e.g. USART1 PA10)
 *   ESP32 RX (GPIO 18) -> STM32 TX (e.g. USART1 PA9)
 *   ESP32 GND          -> STM32 GND
 */
#define STM32_UART_BAUD   115200
#define STM32_UART_TX_PIN 17
#define STM32_UART_RX_PIN 18

#endif /* CONFIG_H */
