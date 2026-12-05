"""Linux ELF archive visibility normalization without changing symbol bindings."""
import struct


def hide_elf_symbols(archive):
    # st_other is one byte. Updating visibility preserves archive member sizes,
    # symbol indexes, relocations and cross-object references.
    data = bytearray(archive.read_bytes())
    if data[:8] != b'!<arch>\n':
        raise RuntimeError('expected a regular archive')
    offset = 8
    while offset < len(data):
        header = data[offset:offset + 60]
        if len(header) != 60 or header[58:60] != b'`\n':
            raise RuntimeError('invalid archive member')
        size = int(header[48:58])
        start = offset + 60
        body = memoryview(data)[start:start + size]
        if len(body) != size:
            raise RuntimeError('truncated archive member')
        if body[:4] == b'\x7fELF':
            if body[:6] != b'\x7fELF\x02\x01' or struct.unpack_from('<HH', body, 16) != (1, 62):
                raise RuntimeError('expected ELF64 x86-64 relocatable object')
            shoff = struct.unpack_from('<Q', body, 40)[0]
            shsize, shnum = struct.unpack_from('<HH', body, 58)
            for index in range(shnum):
                section = shoff + index * shsize
                if struct.unpack_from('<I', body, section + 4)[0] != 2:
                    continue
                symoff, symsize = struct.unpack_from('<QQ', body, section + 24)
                stride = struct.unpack_from('<Q', body, section + 56)[0]
                if stride != 24 or symsize % stride:
                    raise RuntimeError('unexpected ELF symbol table')
                for pos in range(symoff, symoff + symsize, stride):
                    if body[pos + 4] >> 4 in (1, 2) and struct.unpack_from('<H', body, pos + 6)[0] != 0:
                        body[pos + 5] = (body[pos + 5] & ~3) | 2
        offset = start + size + size % 2
    archive.write_bytes(data)
