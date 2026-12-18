/* Copyright 2018 Google LLC
*
* Licensed under the Apache License, Version 2.0 (the "License");
* you may not use this file except in compliance with the License.
* You may obtain a copy of the License at
*
*      http:*www.apache.org/licenses/LICENSE-2.0
*
* Unless required by applicable law or agreed to in writing, software
* distributed under the License is distributed on an "AS IS" BASIS,
* WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
* See the License for the specific language governing permissions and
* limitations under the License.
*/

OUTPUT_ARCH( "riscv" )
ENTRY(_start)

SECTIONS
{
  . = 0x80000000;
  /* Only the randomized layout uses .dv_boot and the two absolute page
     counts. Keep the legacy location counter unchanged for ordinary ELFs. */
  .dv_boot : { KEEP(*(.dv_boot)) }
  . = DEFINED(__dv_text_page) ? 0x80000000 + 0x1000 * __dv_text_page : .;
  .text : { *(.text) }
  /* Populated by restricted stores or randomized layout. Keep random write
     targets outside text, including any explicitly named text subsections. */
  .text.extra : { *(.text.*) }
  . = DEFINED(__dv_data_gap_pages) ? . + 0x1000 * __dv_data_gap_pages : .;
  .dv_store_data ALIGN(0x1000) : {
    __dv_store_data_start = .;
    /* Hypertest links with --gc-sections. A draw with no ordinary LSU
       instruction must still have the requested DV data pages. */
    KEEP(*(.dv_store_data.random.*))
    *(.dv_store_data.*)
    __dv_store_data_end = .;
  }
  ASSERT(SIZEOF(.dv_store_data) == 0 ||
         ADDR(.dv_store_data) >= ADDR(.text) + SIZEOF(.text),
         "restricted store data overlaps text")
  . = ALIGN(0x1000);
  .tohost : { *(.tohost) }
  . = ALIGN(0x1000);
  .page_table : { *(.page_table) }
  .rodata : { *(.rodata .rodata.* .srodata .srodata.*) }
  .data : { *(.data .data.* .sdata .sdata.* .dv_hypertest_context) }
  .user_stack : { *(.user_stack) }
  .kernel_data : { *(.kernel_data) }
  .kernel_stack : { *(.kernel_stack) }
  .bss : {
    __dv_hypertest_bss_start = .;
    *(.bss .bss.* .sbss .sbss.*) *(COMMON)
    __dv_hypertest_bss_end = .;
  }
  .dv_hypertest_stack (NOLOAD) : { *(.dv_hypertest_stack) }
  .dv_hypertest_selftest_data : { *(.dv_hypertest_selftest_data) }
  .dv_hypertest_selftest_stack (NOLOAD) : { *(.dv_hypertest_selftest_stack) }
  _end = .;
  ASSERT(DEFINED(__dv_text_page) == DEFINED(__dv_data_gap_pages) &&
         DEFINED(__dv_text_page) == (SIZEOF(.dv_boot) > 0),
         "incomplete DV random physical layout")
  ASSERT(DEFINED(__dv_text_page) ?
         (_start == 0x80000000 && SIZEOF(.dv_boot) <= 0x1000 &&
          __dv_text_page >= 1 && __dv_text_page <= 64 &&
          h0_start == 0x80000000 + __dv_text_page * 0x1000 &&
          __dv_data_gap_pages >= 1 && __dv_data_gap_pages <= 64 &&
          SIZEOF(.dv_store_data) > 0 &&
          ADDR(.dv_store_data) >= ADDR(.text.extra) + SIZEOF(.text.extra) +
                                 __dv_data_gap_pages * 0x1000 &&
          _end <= 0x88000000) : 1,
         "invalid DV physical layout or image exceeds RAM window")
  /* Two L0 tables cover VA [0, 4 MiB). The kernel permission fixups
     address this contiguous array of 4 KiB PTEs directly. */
  ASSERT(!DEFINED(__dv_translated_boot) ||
         (DEFINED(__dv_text_page) && _end <= 0x80400000),
         "translated DV physical layout exceeds 4 MiB of boot mappings")
  ASSERT(!DEFINED(dv_hypertest_call) || _end <= 0x88000000,
         "DV/hypertest image overlaps hypertest physical-page fixtures")
}
