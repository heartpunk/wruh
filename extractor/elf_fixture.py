"""A single-page AMD64 shared object for static extraction tests."""

import struct
from dataclasses import dataclass


PAGE_SIZE = 0x1000
TEXT = 0x200
DATA = 0x300
RELA_DYN = 0x400
DYNAMIC = 0x600
SECTION_NAMES = 0x700
SECTION_HEADERS = 0x800

# Little-endian ELF64 records, in the field order of <elf.h>.
Ehdr = struct.Struct("<16sHHIQQQIHHHHHH")
Phdr = struct.Struct("<IIQQQQQQ")
Shdr = struct.Struct("<IIQQQQIIQQ")
Sym = struct.Struct("<IBBHQQ")
Rela = struct.Struct("<QQq")
Dyn = struct.Struct("<qQ")

SHT_PROGBITS, SHT_STRTAB, SHT_RELA, SHT_DYNAMIC, SHT_DYNSYM = 1, 3, 4, 6, 11
WRITE, ALLOC, EXEC = 1, 2, 4


@dataclass(frozen=True)
class Section:
    name: str
    kind: int
    flags: int
    offset: int
    contents: bytes
    alignment: int = 1
    link: str | None = None
    info: int = 0
    entry_size: int = 0


def _string_table(names):
    """ELF string references count bytes from the initial empty string."""
    contents = bytearray(b"\0")
    offsets = []
    for name in names:
        offsets.append(len(contents))
        contents.extend(name.encode() + b"\0")
    return bytes(contents), offsets


def _symbol_tables(code_size, import_size, extra_functions):
    # Symbol zero is reserved. The undefined object precedes the functions in .text.
    functions = [("fixture", TEXT, code_size), *extra_functions]
    strings, name_offsets = _string_table(["external", *(name for name, _, _ in functions)])
    global_object, global_function = 0x11, 0x12
    undefined, text_section = 0, 1
    records = [bytes(Sym.size), Sym.pack(name_offsets[0], global_object, 0, undefined, 0, import_size)]
    for name_offset, (_, address, size) in zip(name_offsets[1:], functions, strict=True):
        records.append(Sym.pack(name_offset, global_function, 0, text_section, address, size))
    return b"".join(records), strings


def _data_relocations(relocations):
    return b"".join(
        Rela.pack(DATA + offset, (symbol_index << 32) | relocation_type, addend)
        for offset, relocation_type, symbol_index, addend in relocations
    )


def _dynamic_table(symbol_offset, string_offset, string_size, relocation_size):
    # The loader locates its tables by address and walks them by entry size.
    entries = (
        (5, string_offset),     # DT_STRTAB
        (6, symbol_offset),     # DT_SYMTAB
        (7, RELA_DYN),          # DT_RELA
        (8, relocation_size),   # DT_RELASZ
        (9, Rela.size),         # DT_RELAENT
        (10, string_size),      # DT_STRSZ
        (11, Sym.size),         # DT_SYMENT
        (0, 0),                 # DT_NULL
        (0, 0),                 # spare entry in the fixture
    )
    return b"".join(Dyn.pack(tag, value) for tag, value in entries)


def _section_headers(sections, name_offsets):
    indices = {section.name: index for index, section in enumerate(sections, 1)}
    headers = [bytes(Shdr.size)]  # SHN_UNDEF
    for section, name_offset in zip(sections, name_offsets, strict=True):
        address = section.offset if section.flags & ALLOC else 0
        headers.append(Shdr.pack(
            name_offset, section.kind, section.flags, address, section.offset,
            len(section.contents), indices[section.link] if section.link else 0,
            section.info, section.alignment, section.entry_size,
        ))
    return b"".join(headers)


def _program_headers(dynamic_size):
    # Offset, virtual address and physical address coincide in this image.
    def segment(kind, permissions, offset, size, alignment):
        return Phdr.pack(kind, permissions, offset, offset, offset, size, size, alignment)

    load_page = segment(1, 7, 0, PAGE_SIZE, PAGE_SIZE)          # PT_LOAD, R/W/X
    dynamic_table = segment(2, 6, DYNAMIC, dynamic_size, 8)     # PT_DYNAMIC, R/W
    return load_page + dynamic_table


def _file_header(program_count, section_count, names_index):
    ident = b"\x7fELF" + bytes((2, 1, 1)) + bytes(9)  # ELF64, little-endian, version 1
    return Ehdr.pack(
        ident, 3, 62, 1,                         # ET_DYN, EM_X86_64, EV_CURRENT
        TEXT, Ehdr.size, SECTION_HEADERS, 0,     # entry, program table, section table, flags
        Ehdr.size, Phdr.size, program_count,
        Shdr.size, section_count, names_index,
    )


def _load_image(sections, name_offsets, dynamic_size):
    programs = _program_headers(dynamic_size)
    headers = _section_headers(sections, name_offsets)
    file_header = _file_header(
        program_count=len(programs) // Phdr.size,
        section_count=len(headers) // Shdr.size,
        names_index=len(sections),  # .shstrtab is the last section
    )
    image = bytearray(PAGE_SIZE)

    def place(offset, contents):
        image[offset:offset + len(contents)] = contents

    place(0, file_header)
    place(Ehdr.size, programs)
    for section in sections:
        place(section.offset, section.contents)
    place(SECTION_HEADERS, headers)
    return image


def elf_fixture(path, relocations=(), *, code=b"\xc3", extra_functions=(), import_size=8):
    """Write an ET_DYN image with a 'fixture' function and an undefined 'external' object.

    Relocations supply a data-relative offset, ELF type, symbol index and addend.
    Extra functions supply a name, image-relative address and size.
    """
    if not 0 < len(code) <= DATA - TEXT:
        raise ValueError("fixture code must fit before data")

    # Extra function names and symbols get room beyond the section headers.
    symbol_offset, string_offset = (0xB00, 0xD00) if extra_functions else (0x500, 0x580)
    symbols, strings = _symbol_tables(len(code), import_size, extra_functions)
    fixups = _data_relocations(relocations)
    dynamic = _dynamic_table(symbol_offset, string_offset, len(strings), len(fixups))

    sections = [
        Section(".text", SHT_PROGBITS, ALLOC | EXEC, TEXT, code),
        Section(".data", SHT_PROGBITS, ALLOC | WRITE, DATA, bytes(range(0x80, 0xC0)), alignment=8),
        Section(".rela.dyn", SHT_RELA, ALLOC, RELA_DYN, fixups,
                alignment=8, link=".dynsym", entry_size=Rela.size),
        Section(".dynsym", SHT_DYNSYM, ALLOC, symbol_offset, symbols,
                alignment=8, link=".dynstr", info=1, entry_size=Sym.size),
        Section(".dynstr", SHT_STRTAB, ALLOC, string_offset, strings),
        Section(".dynamic", SHT_DYNAMIC, ALLOC | WRITE, DYNAMIC, dynamic,
                alignment=8, link=".dynstr", entry_size=Dyn.size),
    ]
    names, name_offsets = _string_table([section.name for section in sections] + [".shstrtab"])
    sections.append(Section(".shstrtab", SHT_STRTAB, 0, SECTION_NAMES, names))

    path.write_bytes(_load_image(sections, name_offsets, len(dynamic)))
