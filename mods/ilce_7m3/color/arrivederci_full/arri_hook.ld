/* Arrivederci (full, ILCE-7M3 4.04) hook blob: CODE window VA 0x648A1000 (PA 0x048A1000), 4 KiB. */
OUTPUT_FORMAT("elf32-littlearm")
OUTPUT_ARCH(arm)
ENTRY(arri_header)

MEMORY
{
    CODE (rwx) : ORIGIN = 0x648A1000, LENGTH = 0x1000
}

SECTIONS
{
    . = ORIGIN(CODE);

    .header : ALIGN(4)
    {
        KEEP(*(.header))
        KEEP(*(.header.*))
    } > CODE

    .text : ALIGN(4)
    {
        *(.text)
        *(.text.*)
        *(.rodata)
        *(.rodata.*)
    } > CODE

    .data : ALIGN(4)
    {
        *(.data)
        *(.data.*)
    } > CODE

    .bss (NOLOAD) : ALIGN(4)
    {
        *(.bss)
        *(.bss.*)
        *(COMMON)
    } > CODE

    /DISCARD/ :
    {
        *(.ARM.exidx*)
        *(.ARM.extab*)
        *(.comment*)
        *(.note*)
    }
}
