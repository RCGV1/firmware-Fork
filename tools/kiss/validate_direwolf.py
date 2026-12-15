#!/usr/bin/env python3
"""Offline AX.25/KISS oracle + raw-frame 1200-baud AFSK WAV round trip using pinned Dire Wolf."""

import argparse
import re
import subprocess
from pathlib import Path

PIN = "a231971a652bfb574a4bae9a5d875fbce53d2267"  # Dire Wolf 1.8.1
HERE = Path(__file__).resolve().parent


def run(arguments, **kwargs):
    return subprocess.run(list(map(str, arguments)), check=True, timeout=180, **kwargs)


def validate(args):
    source, output = args.direwolf.resolve(), args.output.resolve()
    actual = run(
        ["git", "-C", source, "rev-parse", "HEAD"], capture_output=True, text=True
    ).stdout.strip()
    if actual != PIN:
        raise ValueError(f"expected Dire Wolf {PIN}, found {actual}")
    if run(
        ["git", "-C", source, "status", "--porcelain", "--untracked-files=no"],
        capture_output=True,
        text=True,
    ).stdout:
        raise ValueError("Dire Wolf tracked source files must be unmodified")
    output.mkdir(parents=True, exist_ok=True)
    (output / "results.json").unlink(missing_ok=True)
    build = output / "direwolf-build"
    run(["cmake", "-S", source, "-B", build, "-DCMAKE_BUILD_TYPE=Release"])
    run(["cmake", "--build", build, "--target", "gen_packets", "atest", "-j", "4"])
    includes = [
        "-DHAVE_STRLCPY",
        "-DHAVE_STRLCAT",
        f"-I{source / 'src'}",
        f"-I{build / 'src'}",
    ]
    objects = build / "src/CMakeFiles/gen_packets.dir"
    core = [
        objects / f"{name}.c.o"
        for name in ("ax25_pad", "ax25_pad2", "textcolor", "fcs_calc")
    ]
    oracle = output / "direwolf_oracle"
    run(
        [
            args.cc,
            "-DKISSUTIL",
            *includes,
            HERE / "direwolf_oracle.c",
            source / "src/kiss_frame.c",
            *core,
            "-lm",
            "-o",
            oracle,
        ]
    )
    adapted = output / "gen_packets_raw.o"
    run(
        [
            args.cc,
            "-DHAVE_STRLCPY",
            "-DHAVE_STRLCAT",
            *includes,
            "-Dmain=direwolf_gen_main",
            "-Dax25_from_text_debug=kiss_raw_from_text_debug",
            "-c",
            source / "src/gen_packets.c",
            "-o",
            adapted,
        ]
    )
    generator = output / "direwolf_raw_generator"
    rest = sorted(
        path for path in objects.glob("*.c.o") if path.name != "gen_packets.c.o"
    )
    run(
        [
            args.cc,
            *includes,
            HERE / "direwolf_raw_generator.c",
            adapted,
            *rest,
            "-lm",
            "-o",
            generator,
        ]
    )
    trigger = output / "one-packet.txt"
    trigger.write_text("N0CALL>MESH:ignored by raw-frame adapter\n")
    results = []
    for size in (0, 4, 16, 64, 128, 200, 255, 256):
        payload = b"\x00\xc0\xdb\xff" if size == 4 else bytes(range(size))
        payload_file = output / f"payload-{size}.bin"
        ax25_file, kiss_file, wav_file = [
            output / f"frame-{size}.{extension}"
            for extension in ("ax25", "kiss", "wav")
        ]
        payload_file.write_bytes(payload)
        run(
            [
                args.codec_fixture.resolve(),
                "N0CALL-15",
                "MESH",
                payload_file,
                ax25_file,
                kiss_file,
            ]
        )
        run([oracle, "N0CALL-15", "MESH", payload_file, ax25_file, kiss_file])
        run([generator, ax25_file, wav_file, trigger], stdout=subprocess.DEVNULL)
        decoded = run(
            [build / "src/atest", "-B", "1200", "-h", wav_file],
            capture_output=True,
            text=True,
            encoding="latin-1",
        ).stdout
        (output / f"atest-{size}.txt").write_text(decoded)
        # atest -h dumps the full decoded frame, without FCS; compare all bytes, including C bits.
        clean = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", decoded)
        dumped = bytearray()
        for line in clean.splitlines():
            match = re.match(
                r"\s*[0-9a-fA-F]{3}:\s+((?:[0-9a-fA-F]{2} ){0,15}[0-9a-fA-F]{2})(?:\s|$)",
                line,
            )
            if match:
                dumped.extend(bytes.fromhex(match[1]))
        if dumped != ax25_file.read_bytes():
            raise AssertionError(
                f"AFSK byte mismatch for {size} information bytes; see {output / f'atest-{size}.txt'}"
            )
        results.append(
            {
                "information_bytes": size,
                "ax25_bytes": len(dumped),
                "oracle": "passed",
                "afsk": "passed",
            }
        )
    import json

    (output / "results.json").write_text(
        json.dumps({"direwolf_commit": actual, "results": results}, indent=2) + "\n"
    )
    print(
        f"Passed independent AX.25/KISS and AFSK round trips for {len(results)} payload sizes; artifacts: {output}"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--direwolf", type=Path, required=True, help="clean checkout of Dire Wolf 1.8.1"
    )
    parser.add_argument("--codec-fixture", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cc", default="cc")
    validate(parser.parse_args())


if __name__ == "__main__":
    main()
