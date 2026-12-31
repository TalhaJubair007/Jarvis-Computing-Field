import gzip, json, pathlib, re, struct, subprocess, sys, zlib

root = pathlib.Path(sys.argv[1])
abi = json.loads(next(root.rglob("rom-module-abi.json")).read_text())
print("ROM drivers:", abi["modules"], "built for", abi["built_for"])
for name in ("devm_of_icc_get", "icc_put", "icc_set_bw", "icc_set_tag", "of_icc_get", "icc_enable", "icc_disable", "module_layout"):
    print("expects", name, [hex(c) for c in abi["imports"].get(name, [])])
for image in sorted(root.rglob("boot*.img")):
    data = image.read_bytes()
    if data[:8] != b"ANDROID!":
        continue
    size = struct.unpack_from("<I", data, 8)[0]
    page = 4096 if struct.unpack_from("<I", data, 40)[0] >= 3 else struct.unpack_from("<I", data, 36)[0]
    kernel = data[page:page + size]
    if kernel[:4] == b"\x02\x21\x4c\x18":
        kernel = subprocess.run(["lz4", "-d", "-c"], input=kernel, capture_output=True).stdout
    elif kernel[:2] == b"\x1f\x8b":
        kernel = gzip.decompress(kernel)
    print("==", image.relative_to(root), "kernel bytes:", len(kernel))
    for banner in sorted(set(re.findall(rb"Linux version \d[^\x00\n]{0,300}", kernel)))[:4]:
        print(banner.decode("latin1"))
    start = kernel.find(b"IKCFG_ST")
    if start >= 0:
        config = zlib.decompressobj(31).decompress(kernel[start + 8:]).decode()
        for line in config.splitlines():
            if re.match(r"(# )?CONFIG_(CC_VERSION_TEXT|CLANG_VERSION|RUSTC_VERSION|LLD_VERSION|CC_HAS_COUNTED_BY|LTO_|AUTOFDO|CFI_CLANG=|INTERCONNECT=|MODVERSIONS)", line):
                print(line)
