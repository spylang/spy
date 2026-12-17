#include <stdio.h>
#include <stdint.h>
#include <math.h>
#include "spy/simd.h"

typedef int8_t i8x4 __attribute__((vector_size(4)));
typedef uint32_t u32x4 __attribute__((vector_size(16)));
typedef int32_t i32x4 __attribute__((vector_size(16)));
typedef int64_t i64x2 __attribute__((vector_size(16)));
typedef float f32x4 __attribute__((vector_size(16)));
typedef double f64x2 __attribute__((vector_size(16)));

int main(void){
  u32x4 ua={0xffffffffu,1,5,7}, ub={1,0xffffffffu,5,3};
  u32x4 umin=spy_simd_min(ua,ub), umax=spy_simd_max(ua,ub);
  printf("u32 min %u %u %u %u max %u %u %u %u\n",umin[0],umin[1],umin[2],umin[3],umax[0],umax[1],umax[2],umax[3]);
  i8x4 i8={-128,-5,5,127}; i8x4 ia=spy_simd_abs_int(i8);
  printf("i8 abs %d %d %d %d\n",ia[0],ia[1],ia[2],ia[3]);
  i32x4 i32={-2147483647-1,-3,0,9}; i32x4 ib=spy_simd_abs_int(i32);
  printf("i32 abs %d %d %d %d\n",ib[0],ib[1],ib[2],ib[3]);
  i64x2 i64={-9223372036854775807LL-1,-7}; i64x2 ic=spy_simd_abs_int(i64);
  printf("i64 abs %lld %lld\n",(long long)ic[0],(long long)ic[1]);
  float n=NAN;
  // lane 2: min/max of -0.0 and +0.0 is unspecified (it depends on the CPU),
  // so both operands are -0.0 there; abs is still checked on -0.0
  f32x4 fa={n,1,-0.0f,-3}, fb={1,n,-0.0f,2};
  f32x4 fmn=spy_simd_min(fa,fb), fmx=spy_simd_max(fa,fb), fab=spy_simd_abs_float(fa);
  printf("f32 min %g %g %g %g max %g %g %g %g abs %g %g %g %g\n",fmn[0],fmn[1],fmn[2],fmn[3],fmx[0],fmx[1],fmx[2],fmx[3],fab[0],fab[1],fab[2],fab[3]);
  f64x2 d={-2.5,0.5}, dm={-0.5,INFINITY};
  f64x2 r=spy_simd_roundeven(d), fl=spy_simd_floor(d), ce=spy_simd_ceil(dm), tr=spy_simd_trunc(dm), sq=spy_simd_sqrt(d), ab=spy_simd_abs_float(d);
  printf("f64 round %g %g floor %g %g ceil %g %g trunc %g %g sqrt %g %g abs %g %g\n",r[0],r[1],fl[0],fl[1],ce[0],ce[1],tr[0],tr[1],sq[0],sq[1],ab[0],ab[1]);
  printf("signbit ceil(-0.5)=%d\n", signbit(ce[0]));
  f32x4 sf={4,-1,2,0}; f32x4 rs=spy_simd_sqrt(sf);
  printf("f32 sqrt %g %g %g %g\n",rs[0],rs[1],rs[2],rs[3]);
  // lanewise (a loop over the scalar libm function, for every compiler)
  f32x4 lx={1,-2,3,INFINITY}; i32x4 le={3,-1,-200,5};
  f32x4 lr=spy_simd_lanewise_ldexp(lx,le);
  printf("f32 ldexp %g %g %g %g\n",lr[0],lr[1],lr[2],lr[3]);
  // the exponent lanes are wider than a C int: they must be clamped
  f64x2 dx={1,-0.0}; i64x2 de={4611686018427387904LL,-5};
  f64x2 dr=spy_simd_lanewise_ldexp(dx,de);
  printf("f64 ldexp %g %g\n",dr[0],dr[1]);
  i64x2 de2={-4611686018427387904LL,1}; f64x2 dr2=spy_simd_lanewise_ldexp(dx,de2);
  printf("f64 ldexp %g %g\n",dr2[0],dr2[1]);
  // unary lanewise: C semantics for the special values, for f32 and f64
  f32x4 ux={0.0f,-0.0f,INFINITY,NAN}; f32x4 us=spy_simd_lanewise_sin(ux);
  printf("f32 sin %g %g %g %g\n",us[0],us[1],us[2],us[3]);
  f64x2 lg={0.0,-1.0}; f64x2 lgr=spy_simd_lanewise_log(lg);
  printf("f64 log %g %g\n",lgr[0],lgr[1]);
  f32x4 ex={1000,-1000,0,-INFINITY}; f32x4 exr=spy_simd_lanewise_exp(ex);
  printf("f32 exp %g %g %g %g\n",exr[0],exr[1],exr[2],exr[3]);
  // fma: a single rounding (the lane 0 of each is exact only if fused), and C
  // semantics for overflow and invalid operations
  f32x4 fx={1.000244140625f,1.5f,3e38f,INFINITY}, fy={1.000244140625f,1.5f,2,0}, fz={-1.00048828125f,0.25f,0,1};
  f32x4 fr=spy_simd_fma(fx,fy,fz);
  printf("f32 fma %g %g %g %g\n",fr[0],fr[1],fr[2],fr[3]);
  f64x2 gx={1.0+0x1p-30,1e308}, gy={1.0+0x1p-30,10}, gz={-(1.0+0x1p-29),0};
  f64x2 gr=spy_simd_fma(gx,gy,gz);
  printf("f64 fma %g %g\n",gr[0],gr[1]);
  return 0;
}
