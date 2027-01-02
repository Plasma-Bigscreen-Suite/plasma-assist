# Whether compiled programs can run on this system, read from the files: nothing is run. The rules
# are those of the suite's probe (`unpacked`, docs/contracts.md section 18), and CI compares the
# two on real programs and real systems. It needs a POSIX awk and od, and no Python.
#
#   awk -f fits.awk OWN... -- FILE...               why FILEs do not fit: "code<TAB>what" lines
#   awk -f fits.awk OWN... --highest LIBRARY PREFIX the newest version LIBRARY defines
#
# OWN are programs of this system; the first compiled one stands for its processor, C library and
# loader. A FILE that is not an ELF file (a script) has nothing to compare. Exit status: 0 it fits
# (or the version is printed), 1 it does not.
#
# Stand-ins for tests: BIGSCREEN_SUITE_LIBDIRS=a:b, these library folders instead of the system's
# (as the suite's probe has it), and AMBIENT_ROOT, a folder that absolute paths of loaders and the
# loader's own files are read under. An installation honours them too: they are as harmless there as
# PATH and LD_LIBRARY_PATH, which the same person could set. At worst the answer is wrong for them,
# and then the programs do not start and the self-check says so; no rights are gained.

function quoted(text,    parts, count, i, out) {
    count = split(text, parts, "'")
    out = "'" parts[1]
    for (i = 2; i <= count; i++) out = out "'\\''" parts[i]
    return out "'"
}

# Reads `size` bytes (0: all) of `file` from offset `at` into B[0...]; returns how many there were.
function load(file, at, size,    command, line, parts, count, i, got) {
    split("", B)
    got = 0
    if (at < 0 || at > 2147483647 || size < 0 || size > 67108864) return 0
    command = "od -A n -v -t u1 -j " sprintf("%d", at) (size ? " -N " sprintf("%d", size) : "") \
        " " quoted(file) " 2>/dev/null"
    while ((command | getline line) > 0) {
        count = split(line, parts, " ")
        for (i = 1; i <= count; i++) B[got++] = parts[i] + 0
    }
    close(command)
    return got
}

# The number of `size` bytes at B[at].
function number(at, size,    value, i) {
    value = 0
    if (LITTLE) for (i = size - 1; i >= 0; i--) value = value * 256 + B[at + i]
    else for (i = 0; i < size; i++) value = value * 256 + B[at + i]
    return value
}

# The text at B[at], up to its zero byte; BAD is set when there is none.
function text(at, got,    out) {
    out = ""
    while (at < got && B[at] != 0) out = out CHAR[B[at++]]
    if (at >= got) BAD = 1
    return out
}

function machine_name(code) {
    return (code in MACHINES) ? MACHINES[code] : "elf-" code
}

# Where in the file the address of a loaded part is; -1: nowhere.
function offset_of(address, k,    i) {
    for (i = 0; i < LOADS; i++)
        if (address >= LOAD[i, "address"] && address < LOAD[i, "address"] + LOAD[i, "size"])
            return address - LOAD[i, "address"] + LOAD[i, "offset"]
    return -1
}

# Reads the header of `file` as X[k, ...]: machine, bits, order. 1: an ELF file, 0: not one,
# -1: there is no such file.
function header(file, k,    got) {
    # Nothing of the file read under this name before may stand for this one.
    X[k, "bits"] = X[k, "order"] = X[k, "machine"] = ""
    got = load(file, 0, 64)
    if (got == 0) return -1
    if (got < 52 || B[0] != 127 || B[1] != 69 || B[2] != 76 || B[3] != 70) return 0
    if (B[4] < 1 || B[4] > 2 || B[5] < 1 || B[5] > 2) return 0
    LITTLE = B[5] == 1
    X[k, "bits"] = 32 * B[4]
    X[k, "order"] = LITTLE ? "little" : "big"
    X[k, "machine"] = machine_name(number(18, 2))
    return 1
}

# Reads all that decides whether `file` can run, as X[k, ...]. 1: read, 0: no ELF file, -1: there
# is no such file, -2: it is damaged or cut off. Only the parts that matter are read.
function elf(file, k,    kind, wide, at, size, entry, count, got, i, j, tag, value, names, dynamic, \
        dynamic_size, program, program_size, given, given_count, wanted, wanted_count, low, high, \
        list, total, own, here, flags, following, auxiliary, versions, library, step) {
    kind = header(file, k)
    if (kind != 1) return kind
    wide = X[k, "bits"] == 64
    at = wide ? number(32, 8) : number(28, 4)
    entry = number(wide ? 54 : 42, 2)
    count = number(wide ? 56 : 44, 2)
    X[k, "interpreter"] = ""
    X[k, "needed"] = X[k, "requires"] = X[k, "defines"] = 0
    X[k, "search"] = ""
    LOADS = dynamic_size = program_size = 0
    if (count == 0) return 1
    if (entry < (wide ? 56 : 32) || count > 4096) return -2
    got = load(file, at, entry * count)
    if (got < entry * count) return -2
    for (i = 0; i < count; i++) {
        here = i * entry
        tag = number(here, 4)
        at = wide ? number(here + 8, 8) : number(here + 4, 4)
        size = wide ? number(here + 32, 8) : number(here + 16, 4)
        if (tag == 1) {
            LOAD[LOADS, "address"] = wide ? number(here + 16, 8) : number(here + 8, 4)
            LOAD[LOADS, "offset"] = at
            LOAD[LOADS++, "size"] = size
        } else if (tag == 2) {
            dynamic = at
            dynamic_size = size
        } else if (tag == 3) {
            program = at
            program_size = size
        }
    }
    BAD = 0
    if (program_size) {
        if (program_size > 4096) return -2
        X[k, "interpreter"] = text(0, load(file, program, program_size))
        if (BAD) return -2
    }
    if (!dynamic_size) return 1

    # The dynamic section: which libraries, and where the names and versions are.
    step = wide ? 16 : 8
    if (dynamic_size > 4096 * step) dynamic_size = 4096 * step
    got = load(file, dynamic, dynamic_size)
    names = given = wanted = own = -1
    total = given_count = wanted_count = 0
    for (i = 0; i + step <= got; i += step) {
        tag = number(i, step / 2)
        value = number(i + step / 2, step / 2)
        if (tag == 0) break
        if (tag == 1) {
            list[total, "at"] = value
            list[total++, "kind"] = "needed"
        } else if (tag == 5) names = value
        else if (tag == 29 || (tag == 15 && own < 0)) own = value  # DT_RUNPATH, else DT_RPATH
        else if (tag == 1879048188) given = value       # DT_VERDEF
        else if (tag == 1879048189) given_count = value
        else if (tag == 1879048190) wanted = value      # DT_VERNEED
        else if (tag == 1879048191) wanted_count = value
    }
    if (i + step > got) return -2
    if (names < 0) return 1
    names = offset_of(names)
    if (names < 0) return -2
    if (own >= 0) {
        list[total, "at"] = own
        list[total++, "kind"] = "search"
    }

    # The versions it defines, but for the first entry: the library's own name.
    if (given >= 0) {
        got = load(file, offset_of(given), 65536)
        at = 0
        for (i = 0; i < given_count; i++) {
            if (at + 20 > got) return -2
            flags = number(at + 2, 2)
            auxiliary = at + number(at + 12, 4)
            following = number(at + 16, 4)
            if (auxiliary + 8 > got) return -2
            if (flags % 2 == 0) {
                list[total, "at"] = number(auxiliary, 4)
                list[total++, "kind"] = "defines"
            }
            if (!following) break
            at += following
        }
    }
    # The versions it needs, library by library; the loader does not insist on a weak one.
    if (wanted >= 0) {
        got = load(file, offset_of(wanted), 65536)
        at = 0
        for (i = 0; i < wanted_count; i++) {
            if (at + 16 > got) return -2
            versions = number(at + 2, 2)
            list[total, "at"] = number(at + 4, 4)
            list[total++, "kind"] = "library"
            here = at + number(at + 8, 4)
            following = number(at + 12, 4)
            for (j = 0; j < versions; j++) {
                if (here + 16 > got) return -2
                if (int(number(here + 4, 2) / 2) % 2 == 0) {
                    list[total, "at"] = number(here + 8, 4)
                    list[total++, "kind"] = "version"
                }
                value = number(here + 12, 4)
                if (!value) break
                here += value
            }
            if (!following) break
            at += following
        }
    }
    if (!total) return 1

    # All the names, from the one part of the string table that holds them.
    low = high = list[0, "at"]
    for (i = 1; i < total; i++) {
        if (list[i, "at"] < low) low = list[i, "at"]
        if (list[i, "at"] > high) high = list[i, "at"]
    }
    got = load(file, names + low, high - low + 4096)
    for (i = 0; i < total; i++) {
        value = text(list[i, "at"] - low, got)
        kind = list[i, "kind"]
        if (kind == "needed") X[k, "needed", X[k, "needed"]++] = value
        else if (kind == "search") X[k, "search"] = value
        else if (kind == "defines") {
            X[k, "defined", value] = 1
            X[k, "defines", X[k, "defines"]++] = value
        } else if (kind == "library") library = value
        else {
            X[k, "requires", X[k, "requires"]] = value
            X[k, "requires of", X[k, "requires"]++] = library
        }
    }
    return BAD ? -2 : 1
}

# The C library a loader belongs to, from the loader's file name.
function libc_kind(loader) {
    sub(/.*\//, "", loader)
    if (loader ~ /^ld-musl/) return "musl"
    return loader ~ /^(ld-linux|ld64?\.so|ld-[0-9])/ ? "glibc" : "other"
}

function add_folder(folder) {
    if (folder ~ /^\// && !((ROOT folder) in SEEN)) {
        SEEN[ROOT folder] = 1
        FOLDER[FOLDERS++] = ROOT folder
    }
}

# {library: paths} of glibc's /etc/ld.so.cache, which says which copy the loader takes.
function read_cache(    got, start, count, i, at, path, name) {
    got = load(ROOT "/etc/ld.so.cache", 0, 0)
    for (start = 0; start + 48 <= got; start++)
        # "glibc-ld.so.cache1.1"
        if (B[start] == 103 && B[start + 1] == 108 && B[start + 5] == 45 && B[start + 8] == 46 \
            && B[start + 12] == 99 && B[start + 17] == 49 && B[start + 19] == 49) break
    if (start + 48 > got) return
    LITTLE = B[start + 28] % 4 != 3
    count = number(start + 20, 4)
    for (i = 0; i < count && start + 48 + i * 24 + 24 <= got; i++) {
        at = start + number(start + 48 + i * 24 + 8, 4)
        path = text(at, got)
        # Builds for a newer processor are the same version, and only some computers use them.
        if (path ~ /\/glibc-hwcaps\//) continue
        name = path
        sub(/.*\//, "", name)
        CACHED[name] = CACHED[name] path "\n"
    }
}

# Every folder libraries are looked for in, in the loader's order.
function find_folders(    parts, count, i, line, named, machine) {
    if (ENVIRON["BIGSCREEN_SUITE_LIBDIRS"] != "") {
        count = split(ENVIRON["BIGSCREEN_SUITE_LIBDIRS"], parts, ":")
        for (i = 1; i <= count; i++) if (parts[i] != "") FOLDER[FOLDERS++] = parts[i]
        FIRST = FOLDERS
        return
    }
    count = split(ENVIRON["LD_LIBRARY_PATH"], parts, ":")
    for (i = 1; i <= count; i++) add_folder(parts[i])
    FIRST = FOLDERS
    machine = X["own", "machine"]
    if (libc_kind(X["own", "interpreter"]) == "musl") {
        named = ""
        while ((getline line < (ROOT "/etc/ld-musl-" machine ".path")) > 0) named = named ":" line
        if (named == "") named = "/lib:/usr/local/lib:/usr/lib"
        count = split(named, parts, ":")
        for (i = 1; i <= count; i++) add_folder(parts[i])
        return
    }
    read_cache()
    sub(/64le$/, "", machine)
    add_folder("/lib/" machine "-linux-gnu")
    add_folder("/usr/lib/" machine "-linux-gnu")
    add_folder("/lib64")
    add_folder("/usr/lib64")
    add_folder("/lib")
    add_folder("/usr/lib")
}

# The library `name` as programs here find it, read as X[name, ...]; 0 when there is none. A copy
# for another architecture, or what is no ELF file, is passed over, as the loader does.
function library(name,    i, places, count, total, paths) {
    if (name in FOUND) return FOUND[name]
    total = 0
    for (i = 0; i < FIRST; i++) paths[total++] = FOLDER[i] "/" name
    if (name in CACHED) {
        count = split(CACHED[name], places, "\n")
        for (i = 1; i < count; i++) paths[total++] = ROOT places[i]
    }
    for (i = FIRST; i < FOLDERS; i++) paths[total++] = FOLDER[i] "/" name
    FOUND[name] = 0
    for (i = 0; i < total; i++) {
        if (header(paths[i], "library") != 1) continue
        if (X["library", "machine"] != X["own", "machine"] || X["library", "bits"] != X["own", "bits"])
            continue
        FOUND[name] = elf(paths[i], name) == 1 ? 1 : -1
        break
    }
    return FOUND[name]
}

# `whole` with every `old` in it, as it is written, replaced by `new`.
function replaced(whole, old, new,    out, at) {
    out = ""
    while ((at = index(whole, old)) > 0) {
        out = out substr(whole, 1, at - 1) new
        whole = substr(whole, at + length(old))
    }
    return out whole
}

# The same for the program being checked, whose own folders come first: under which name X has the
# library; "" when there is none.
function provider(name,    i, count, places, path) {
    count = split(X["file", "search"], places, ":")
    for (i = 1; i <= count; i++) {
        if (places[i] !~ /^\//) continue
        path = ROOT places[i] "/" name
        if (header(path, "library") != 1) continue
        if (X["library", "machine"] != X["own", "machine"] || X["library", "bits"] != X["own", "bits"])
            continue
        if (!(path in FOUND)) FOUND[path] = elf(path, path) == 1 ? 1 : -1
        return path
    }
    return library(name) ? name : ""
}

function wrong(code, what) {
    printf "%s\t%s\n", code, what
    WRONG++
}

# musl's loader is the C library, and takes itself for any library of these names.
function musl_own(name) {
    sub(/\..*/, "", name)
    return name ~ /^(libc|libpthread|librt|libm|libdl|libutil|libxnet)$/
}

function check(file,    read, shown, folder, from, loader, kind, i, j, name, version, lacking, private, musl) {
    shown = file
    sub(/.*\//, "", shown)
    shown = shown ": "
    read = elf(file, "file")
    if (read == 0) return
    if (read < 0) return wrong("binary.unreadable", shown "it is damaged or cut off")
    if (!OWN) return wrong("binary.system-unknown", \
        shown "this system's own programs could not be read to compare")
    if (X["file", "machine"] != X["own", "machine"] || X["file", "bits"] != X["own", "bits"] \
        || X["file", "order"] != X["own", "order"])
        return wrong("binary.machine-mismatch", shown "it is for " X["file", "machine"] \
            " and this system runs " X["own", "machine"])
    # $ORIGIN is the folder the program is in.
    folder = file
    if (!sub(/\/[^\/]*$/, "", folder)) folder = "."
    X["file", "search"] = replaced(replaced(X["file", "search"], "${ORIGIN}", folder), "$ORIGIN", folder)
    loader = X["file", "interpreter"]
    musl = loader ~ /ld-musl-/
    if (loader != "") {
        kind = libc_kind(loader)
        # Also with a compatibility layer such as gcompat installed.
        if (kind != libc_kind(X["own", "interpreter"]))
            return wrong("binary.libc-mismatch", shown "it is for " kind " and this system has " \
                libc_kind(X["own", "interpreter"]))
        if (load(ROOT loader, 0, 4) == 0)
            return wrong("binary.loader-missing", shown loader " is missing")
    }
    for (i = 0; i < X["file", "needed"]; i++) {
        name = X["file", "needed", i]
        if (musl && musl_own(name)) continue
        from = provider(name)
        if (from == "") {
            wrong("binary.library-missing", shown name " is not installed")
            continue
        }
        # A library without versions, or one that cannot be read, has nothing to compare.
        if (FOUND[from] < 0 || !X[from, "defines"]) continue
        lacking = ""
        private = 0
        for (j = 0; j < X["file", "requires"]; j++) {
            version = X["file", "requires", j]
            if (X["file", "requires of", j] != name || (from, "defined", version) in X) continue
            lacking = lacking (lacking == "" ? "" : ", ") version
            if (version ~ /PRIVATE_API/) private = 1
        }
        if (lacking != "")
            wrong(private ? "qt.private-api-tag" : "binary.version-missing", shown name " has no " lacking)
    }
}

# Whether the dotted number `one` is higher than `other`.
function higher(one, other,    a, b, count, i) {
    count = split(one, a, ".")
    i = split(other, b, ".")
    if (i > count) count = i
    for (i = 1; i <= count; i++) if (a[i] + 0 != b[i] + 0) return a[i] + 0 > b[i] + 0
    return 0
}

function highest(name, prefix,    i, version, best) {
    best = ""
    if (library(name) != 1) return best
    for (i = 0; i < X[name, "defines"]; i++) {
        version = X[name, "defines", i]
        if (index(version, prefix) != 1) continue
        version = substr(version, length(prefix) + 1)
        if (version ~ /^[0-9]+(\.[0-9]+)*$/ && (best == "" || higher(version, best))) best = version
    }
    return best
}

BEGIN {
    for (i = 1; i < 256; i++) CHAR[i] = sprintf("%c", i)
    split("3 i386 21 ppc64le 22 s390x 40 arm 62 x86_64 183 aarch64 243 riscv64 258 loongarch64", NAMES, " ")
    for (i = 1; i in NAMES; i += 2) MACHINES[NAMES[i]] = NAMES[i + 1]
    ROOT = ENVIRON["AMBIENT_ROOT"]
    FOLDERS = FIRST = WRONG = OWN = 0
    for (i = 1; i < ARGC && ARGV[i] != "--" && ARGV[i] != "--highest"; i++)
        if (!OWN && elf(ARGV[i], "own") == 1 && X["own", "interpreter"] != "") OWN = 1
    if (OWN) find_folders()
    if (ARGV[i] == "--highest") {
        found = highest(ARGV[i + 1], ARGV[i + 2])
        if (found == "") exit 1
        print found
        exit 0
    }
    for (i++; i < ARGC; i++) check(ARGV[i])
    exit WRONG ? 1 : 0
}
