// SPDX-License-Identifier: GPL-3.0-or-later
// SSE2 is guaranteed on Win64. Test the exact bits being transferred. If a
// vector contains Inf/NaN the candidate remains uncommitted and is discarded.
#pragma once
#include <emmintrin.h>
static inline bool copyFinite(float* dst,const float* src,size_t count)noexcept{
 const auto exp=_mm_set1_epi32(0x7f800000);
 auto flags=_mm_setzero_si128();
 size_t i=0;
 for(;i+4<=count;i+=4){
  const auto v=_mm_loadu_si128(reinterpret_cast<const __m128i*>(src+i));
  flags=_mm_or_si128(flags,_mm_cmpeq_epi32(_mm_and_si128(v,exp),exp));
  if(dst)_mm_storeu_si128(reinterpret_cast<__m128i*>(dst+i),v);
 }
 if(_mm_movemask_epi8(flags))return false;
 for(;i<count;i++){float v=src[i];if(!isfinite(v))return false;if(dst)dst[i]=v;}
 return true;
}
static constexpr size_t guardFloats=16;
static constexpr float guardWord=-87654.625f;
static bool guardIntact(const float*p)noexcept{
 for(size_t i=0;i<guardFloats;i++)if(p[i]!=guardWord)return false;
 return true;
}
