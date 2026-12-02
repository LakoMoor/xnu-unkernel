/* SPDX-License-Identifier: BSD-2-Clause */
#pragma once

#include <sys/types.h>

/* Darwin annotations used by the XNU headers that describe the wire ABI. */
#define __private_extern__ __attribute__((visibility("hidden")))
#define __kernel_ptr_semantics
#define __enum_decl(name, type, ...) typedef type name; enum __VA_ARGS__
#define __options_decl __enum_decl
#define __enum_closed_decl __enum_decl
#define __options_closed_decl __enum_decl

/* Use native integer types alongside Mach's 32-bit natural_t. */
#define _BSD_I386__TYPES_H_
#define _BSD_ARM__TYPES_H_
typedef unsigned int __darwin_natural_t;
