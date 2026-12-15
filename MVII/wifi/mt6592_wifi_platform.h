#pragma once
#include <stdint.h>
uint64_t mt6592_timer_microseconds(void);
void mt6592_pmic_charger_service(void);
void mt6592_bootstatus_log_text(const char *);
