/* Copy this file to config.h (same folder) and fill in your Wi-Fi, MQTT, and backend credentials.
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

/* ---- Broker Root CA Certificate (PEM) ----
 * EMQX Cloud Serverless uses DigiCert Global Root G2.
 * Download the current CA certificate from:
 *   EMQX Cloud Console -> EMQX Brokers -> <your broker> -> Overview -> CA Certificate
 * and replace this PEM string if your broker uses a different root CA.
 */
static const char MQTT_CA_CERT[] =
    "-----BEGIN CERTIFICATE-----\n"
    "MIIDjjCCAnagAwIBAgIQAzrx5qcRqaC7KGSxHQn65TANBgkqhkiG9w0BAQsFADBh\n"
    "MQswCQYDVQQGEwJVUzEVMBMGA1UEChMMRGlnaUNlcnQgSW5jMRkwFwYDVQQLExB3\n"
    "d3cuZGlnaWNlcnQuY29tMSAwHgYDVQQDExdEaWdpQ2VydCBHbG9iYWwgUm9vdCBH\n"
    "MjAeFw0xMzA4MDExMjAwMDBaFw0zODAxMTUxMjAwMDBaMGExCzAJBgNVBAYTAlVT\n"
    "MRUwEwYDVQQKEwxEaWdpQ2VydCBJbmMxGTAXBgNVBAsTEHd3dy5kaWdpY2VydC5j\n"
    "b20xIDAeBgNVBAMTF0RpZ2lDZXJ0IEdsb2JhbCBSb290IEcyMIIBIjANBgkqhkiG\n"
    "9w0BAQEFAAOCAQ8AMIIBCgKCAQEAuzfNNNx7a8myaJCtSnX/RrohCgiN9RlUyfuI\n"
    "2/Ou8jqJkTx65qsGGmvPrC3oXgkkRLpimn7Wo6h+4FR1IAWsULecYxpsMNzaHxmx\n"
    "1x7e/dfgy5SDN67sH0NO3Xss0r0upS/kqbitOtSZpLYl6ZtrAGCSYP9PIUkY92eQ\n"
    "q2EGnI/yuum06ZIya7XzV+hdG82MHauVBJVJ8zUtluNJbd134/tJS7SsVQepj5Wz\n"
    "tCO7TG1F8PapspUwtP1MVYwnSlcUfIKdzXOS0xZKBgyMUNGPHgm+F6HmIcr9g+UQ\n"
    "vIOlCsRnKPZzFBQ9RnbDhxSJITRNrw9FDKZJobq7nMWxM4MphQIDAQABo0IwQDAP\n"
    "BgNVHRMBAf8EBTADAQH/MA4GA1UdDwEB/wQEAwIBhjAdBgNVHQ4EFgQUTiJUIBiV\n"
    "5uNu5g/6+rkS7QYXjzkwDQYJKoZIhvcNAQELBQADggEBAGBnKJRvDkhj6zHd6mcY\n"
    "1Yl9PMWLSn/pvtsrF9+wX3N3KjITOYFnQoQj8kVnNeyIv/iPsGEMNKSuIEyExtv4\n"
    "NeF22d+mQrvHRAiGfzZ0JFrabA0UWTW98kndth/Jsw1HKj2ZL7tcu7XUIOGZX1NG\n"
    "Fdtom/DzMNU+MeKNhJ7jitralj41E6Vf8PlwUHBHQRFXGU7Aj64GxJUTFy8bJZ91\n"
    "8rGOmaFvE7FBcf6IKshPECBV1/MUReXgRPTqh5Uykw7+U0b6LJ3/iyK5S9kJRaTe\n"
    "pLiaWN0bfVKfjllDiIGknibVb63dDcY3fe0Dkhvld1927jyNxF1WW6LZZm6zNTfl\n"
    "MrY=\n"
    "-----END CERTIFICATE-----\n";

/* ---- Backend HTTPS Endpoint & Device Token (ADRs 0009, 0011) ----
 * BACKEND_URL has no trailing slash (e.g. "https://airpin-api.example.com").
 * Set BACKEND_USE_TLS to 1 for HTTPS (recommended; verifies BACKEND_CA_CERT),
 * or 0 only for plain HTTP on a local lab LAN during bench testing.
 *
 * Generate DEVICE_TOKEN once:
 *   python -c "import secrets, hashlib; t=secrets.token_urlsafe(32); print('DEVICE_TOKEN:', t); print('DEVICE_TOKEN_SHA256:', hashlib.sha256(t.encode()).hexdigest())"
 * Put DEVICE_TOKEN here (never printed to Serial) and DEVICE_TOKEN_SHA256 in backend/.env.
 */
#define BACKEND_URL     "https://your-backend.example.com"
#define BACKEND_USE_TLS 1
#define DEVICE_TOKEN    "REPLACE_WITH_RANDOM_DEVICE_TOKEN"

/* ---- Backend Host Root CA Certificate (PEM) ----
 * Replace with the root CA of the host serving BACKEND_URL (need not be MQTT_CA_CERT;
 * e.g. ISRG Root X1 for Let's Encrypt, or Google Trust Services GTS Root R1/R4).
 */
static const char BACKEND_CA_CERT[] =
    "-----BEGIN CERTIFICATE-----\n"
    "REPLACE_WITH_BACKEND_HOST_ROOT_CA_PEM\n"
    "-----END CERTIFICATE-----\n";

/* ---- MQTT Topics (must match backend/.env) ---- */
#define MQTT_TOPIC_EVENTS  "wand/events"
#define MQTT_TOPIC_CMD     "wand/cmd"
#define MQTT_TOPIC_STATUS  "wand/status"
#define MQTT_TOPIC_RETIRED "wand/retired"

/* ---- UART link to STM32 Nucleo-F411RE (115200 8N1, 3.3V logic) ----
 * Wiring (cross TX/RX + share GND):
 *   ESP32 TX (GPIO 17) -> STM32 RX (e.g. USART1 PA10)
 *   ESP32 RX (GPIO 16 on ESP32 DevKit V1, or GPIO 18 on ESP32-S3) -> STM32 TX (e.g. USART1 PA9)
 *   ESP32 GND          -> STM32 GND
 */
#define STM32_UART_BAUD   115200
#define STM32_UART_TX_PIN 17
#define STM32_UART_RX_PIN 18

#endif /* CONFIG_H */
