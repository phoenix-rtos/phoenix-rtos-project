/*
 * Phoenix-RTOS
 *
 * Board config for armv7m4-stm32l4x6-nucleo
 *
 * Copyright 2022 Phoenix Systems
 * Author: Lukasz Kosinski
 *
 * This file is part of Phoenix-RTOS.
 *
 * %LICENSE%
 */

#ifndef _BOARD_CONFIG_H_
#define _BOARD_CONFIG_H_

#define TTY2         1
#define UART_CONSOLE 2
#define TTY2_DMA     1

#define BUILTIN_POSIXSRV 1

/* Builtin coredump server keeps the last dump in this plo map */
#define BUILTIN_COREDUMPSRV_RAM 1
#define COREDUMPSRV_RAM_MAP     "coredump"

#endif
