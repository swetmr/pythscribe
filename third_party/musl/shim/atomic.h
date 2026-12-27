/* PythScribe #534: the a_clz_64 shim for musl src/math/fma.c, which includes "atomic.h".
   Lines 297-316 of musl v1.2.5 src/internal/atomic.h, VERBATIM (the generic a_clz_64; a_clz_32 is not
   defined on wasm32, so the #else arm is the one compiled). musl COPYRIGHT (MIT) applies. */
#include <stdint.h>
#ifndef a_clz_64
#define a_clz_64 a_clz_64
static inline int a_clz_64(uint64_t x)
{
#ifdef a_clz_32
	if (x>>32)
		return a_clz_32(x>>32);
	return a_clz_32(x) + 32;
#else
	uint32_t y;
	int r;
	if (x>>32) y=x>>32, r=0; else y=x, r=32;
	if (y>>16) y>>=16; else r |= 16;
	if (y>>8) y>>=8; else r |= 8;
	if (y>>4) y>>=4; else r |= 4;
	if (y>>2) y>>=2; else r |= 2;
	return r | !(y>>1);
#endif
}
#endif
