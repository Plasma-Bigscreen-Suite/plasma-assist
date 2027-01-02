"""Minimal ELF files, for what reads programs instead of running them. Standard library only."""

import struct

GLIBC, MUSL = "/lib64/ld-linux-x86-64.so.2", "/lib/ld-musl-x86_64.so.1"
X86, ARM64 = 62, 183


def elf(
    machine: int = X86,
    bits: int = 64,
    order: str = "<",
    interpreter: str = "",
    requires: dict[str, list[str]] | None = None,
    weak: tuple[str, ...] = (),
    defines: tuple[str, ...] = (),
    cut: int = 0,
    search: str = "",
    rpath: str = "",
) -> bytes:
    """A minimal ELF file whose addresses are its file offsets: the libraries and versions it
    `requires`, the versions it `defines`, its own library folders (`search`, or `rpath` as older ones).
    `cut` bytes are missing at the end."""
    requires = requires or {}
    word = "Q" if bits == 64 else "I"
    names = bytearray(b"\0")

    def name(text: str) -> int:
        at = len(names)
        names.extend(text.encode() + b"\0")
        return at

    entries = [(1, name(library)) for library in requires]
    entries += [(tag, name(folders)) for tag, folders in ((15, rpath), (29, search)) if folders]
    given = wanted = b""
    versions = ["base", *defines] if defines else []
    for index, text in enumerate(versions):
        more = 28 if index + 1 < len(versions) else 0
        given += struct.pack(order + "HHHHIII", 1, index == 0, index + 1, 1, 0, 20, more)
        given += struct.pack(order + "II", name(text), 0)
    versioned = [(library, texts) for library, texts in requires.items() if texts]
    for index, (library, texts) in enumerate(versioned):
        more = 16 + 16 * len(texts) if index + 1 < len(versioned) else 0
        wanted += struct.pack(order + "HHIII", 1, len(texts), name(library), 16, more)
        for at, text in enumerate(texts):
            following = 16 if at + 1 < len(texts) else 0
            wanted += struct.pack(order + "IHHII", 0, 2 * (text in weak), 2, name(text), following)
    head, entry, step = (64, 56, 16) if bits == 64 else (52, 32, 8)
    program = interpreter.encode() + b"\0" if interpreter else b""
    dynamic_at = head + 3 * entry + len(program)
    names_at = dynamic_at + (len(entries) + 2 + 2 * bool(given) + 2 * bool(wanted)) * step
    given_at = names_at + len(names)
    wanted_at = given_at + len(given)
    entries.append((5, names_at))
    if given:
        entries += [(0x6FFFFFFC, given_at), (0x6FFFFFFD, len(versions))]
    if wanted:
        entries += [(0x6FFFFFFE, wanted_at), (0x6FFFFFFF, len(versioned))]
    entries.append((0, 0))
    dynamic = b"".join(struct.pack(order + ("qQ" if bits == 64 else "iI"), *pair) for pair in entries)
    total = wanted_at + len(wanted)

    def segment(kind: int, at: int, size: int) -> bytes:
        if bits == 64:
            return struct.pack(order + "IIQQQQQQ", kind, 4, at, at, at, size, size, 1)
        return struct.pack(order + "IIIIIIII", kind, at, at, at, size, size, 4, 1)

    out = b"\x7fELF" + bytes([bits // 32, 1 if order == "<" else 2, 1]) + bytes(9)
    out += struct.pack(
        order + "HHI" + word * 3 + "IHHHHHH", 3, machine, 1, 0, head, 0, 0, head, entry, 3, 0, 0, 0
    )
    out += segment(1, 0, total)
    out += segment(3, head + 3 * entry, len(program)) if program else segment(0, 0, 0)
    out += segment(2, dynamic_at, len(dynamic)) + program + dynamic + bytes(names) + given + wanted
    return out[: len(out) - cut]


def loader_cache(paths: list[str], old: bool = False) -> bytes:
    """glibc's /etc/ld.so.cache for these libraries; `old`: with the older format in front."""
    names = bytearray()
    entries = b""
    start = 48 + 24 * len(paths)
    for path in paths:
        at = start + len(names)
        names.extend(path.encode() + b"\0")
        entries += struct.pack("<iIIIQ", 0x303, at + path.rindex("/") + 1, at, 0, 0)
    new = b"glibc-ld.so.cache1.1" + struct.pack("<II", len(paths), len(names)) + bytes([2]) + bytes(19)
    front = b"ld.so-1.7.0\0" + struct.pack("<I", 1) + bytes(16) if old else b""
    return front + new + entries + bytes(names)
