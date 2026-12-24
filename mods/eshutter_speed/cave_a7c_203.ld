/* Linker script for ILCE-7C 2.03 av-cam.bin executable code cave.
 * Placed at VA 0x635c6600 (PA 0x035c6600, 640 bytes inside ORIL page 0).
 */
ENTRY(stub_get_tv_max)
SECTIONS
{
    . = 0x635c6600;
    .text : {
        *(.text*)
        *(.rodata*)
    }
    /DISCARD/ : {
        *(.ARM.exidx*)
        *(.ARM.extab*)
        *(.comment*)
        *(.note*)
    }
}
ASSERT((. - 0x635c6600) == 0x280, "Cave binary must be exactly 640 bytes")
