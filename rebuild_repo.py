#!/usr/bin/env python3

import argparse
import base64
import re
from pathlib import Path


FILE_START = b"========== FILE =========="
DATA_START = b"========== DATA =========="
FILE_END = "========== END FILE =========="


def find_line_marker(content: bytes, marker: bytes, position: int):
    while True:
        marker_start = content.find(marker, position)

        if marker_start == -1:
            return None

        line_end = marker_start + len(marker)

        if content[line_end:line_end + 2] == b"\r\n":
            return marker_start, line_end + 2

        if content[line_end:line_end + 1] == b"\n":
            return marker_start, line_end + 1

        position = marker_start + 1


def find_parts(input_file: Path):

    parent = input_file.parent
    stem = input_file.stem
    suffix = input_file.suffix

    parts = []

    # Main file
    if input_file.exists():
        parts.append(
            (0, input_file)
        )

    # _001, _002, ...
    pattern = re.compile(
        rf"^{re.escape(stem)}_(\d+){re.escape(suffix)}$"
    )

    for path in parent.iterdir():

        if not path.is_file():
            continue

        match = pattern.match(
            path.name
        )

        if match:
            index = int(
                match.group(1)
            )

            parts.append(
                (index, path)
            )

    parts.sort(
        key=lambda x: x[0]
    )

    return [
        path
        for _, path in parts
    ]


def parse_file_blocks(content: bytes):

    position = 0

    while True:
        file_marker = find_line_marker(
            content,
            FILE_START,
            position
        )

        if file_marker is None:
            break

        start, header_start = file_marker
        data_marker = find_line_marker(
            content,
            DATA_START,
            header_start
        )

        if data_marker is None:
            raise ValueError(
                "Invalid FILE header"
            )

        header_end, data_start = data_marker
        header = content[
            start:header_end
        ].decode("utf-8")

        # --------------------------------------------------------
        # Parse metadata
        # --------------------------------------------------------
        path = None
        file_type = None
        chunk = None

        for line in header.splitlines():

            if line.startswith("PATH: "):
                path = line[6:]

            elif line.startswith("TYPE: "):
                file_type = line[6:]

            elif line.startswith("CHUNK: "):
                chunk = line[7:]

        if not path:
            raise ValueError(
                "Missing PATH"
            )

        if file_type not in (
            "UTF-8",
            "BASE64"
        ):
            raise ValueError(
                f"Invalid TYPE for {path}: "
                f"{file_type}"
            )

        if not chunk:
            raise ValueError(
                f"Missing CHUNK for {path}"
            )

        # --------------------------------------------------------
        # Find data
        # --------------------------------------------------------
        end = content.find(
            FILE_END.encode(),
            data_start
        )

        if end == -1:
            raise ValueError(
                f"Missing END FILE for {path}"
            )

        data = content[
            data_start:end
        ]

        # Remove the separator newline.
        if data.endswith(b"\r\n"):
            data = data[:-2]
        elif data.endswith(b"\n"):
            data = data[:-1]

        chunk_index, total_chunks = map(
            int,
            chunk.split("/")
        )

        yield {
            "path": path,
            "type": file_type,
            "chunk_index": chunk_index,
            "total_chunks": total_chunks,
            "data": data,
        }

        position = (
            end
            + len(FILE_END.encode())
        )


def rebuild_folder(
    input_path,
    output_folder
):

    input_file = Path(
        input_path
    ).resolve()

    output_root = Path(
        output_folder
    ).absolute().resolve()

    parts = find_parts(
        input_file
    )

    if not parts:
        raise ValueError(
            f"No input files found for "
            f"{input_file}"
        )

    print("Input parts:")

    for part in parts:
        print(f"  {part}")

    print()

    output_root.mkdir(
        parents=True,
        exist_ok=True
    )

    # ------------------------------------------------------------
    # Collect chunks
    #
    # key = original file path
    # value = list of chunks
    # ------------------------------------------------------------
    files = {}

    for part_file in parts:

        print(
            f"[READ] {part_file}"
        )

        content = part_file.read_bytes()

        for block in parse_file_blocks(
            content
        ):

            key = block["path"]

            if key not in files:
                files[key] = []

            files[key].append(
                block
            )

    restored = 0

    # ------------------------------------------------------------
    # Rebuild every original file
    # ------------------------------------------------------------
    for relative_path, chunks in files.items():

        # --------------------------------------------------------
        # Sort by chunk index
        # --------------------------------------------------------
        chunks.sort(
            key=lambda x:
                x["chunk_index"]
        )

        total_chunks = chunks[0][
            "total_chunks"
        ]

        # --------------------------------------------------------
        # Validate chunk count
        # --------------------------------------------------------
        if len(chunks) != total_chunks:

            raise ValueError(
                f"Missing chunks for "
                f"{relative_path}: "
                f"expected {total_chunks}, "
                f"found {len(chunks)}"
            )

        # --------------------------------------------------------
        # Validate chunk numbering
        # --------------------------------------------------------
        expected = list(
            range(
                1,
                total_chunks + 1
            )
        )

        actual = [
            c["chunk_index"]
            for c in chunks
        ]

        if actual != expected:

            raise ValueError(
                f"Invalid chunk sequence "
                f"for {relative_path}: "
                f"{actual}"
            )

        # --------------------------------------------------------
        # Validate TYPE
        # --------------------------------------------------------
        file_types = {
            c["type"]
            for c in chunks
        }

        if len(file_types) != 1:

            raise ValueError(
                f"Inconsistent TYPE for "
                f"{relative_path}"
            )

        file_type = chunks[0]["type"]

        # --------------------------------------------------------
        # Combine chunks
        # --------------------------------------------------------
        combined = b"".join(
            c["data"]
            for c in chunks
        )

        # --------------------------------------------------------
        # Decode Base64 if necessary
        # --------------------------------------------------------
        if file_type == "BASE64":

            try:
                original_data = (
                    base64.b64decode(
                        combined,
                        validate=True
                    )
                )

            except Exception as e:

                raise ValueError(
                    f"Invalid Base64 for "
                    f"{relative_path}: {e}"
                )

        else:

            # UTF-8 is stored as original bytes.
            original_data = combined

            # Verify it really is valid UTF-8.
            try:
                original_data.decode(
                    "utf-8"
                )

            except UnicodeDecodeError as e:

                raise ValueError(
                    f"Invalid UTF-8 data for "
                    f"{relative_path}: {e}"
                )

        # --------------------------------------------------------
        # Security check
        # --------------------------------------------------------
        relative = Path(
            relative_path
        )

        if relative.is_absolute():

            raise ValueError(
                f"Absolute path is not allowed: "
                f"{relative_path}"
            )

        target = (
            output_root / relative
        ).resolve()

        try:

            target.relative_to(
                output_root
            )

        except ValueError:

            raise ValueError(
                f"Unsafe path detected: "
                f"{relative_path}"
            )

        # --------------------------------------------------------
        # Write file
        # --------------------------------------------------------
        target.parent.mkdir(
            parents=True,
            exist_ok=True
        )

        target.write_bytes(
            original_data
        )

        print(
            f"[OK]   {relative_path} "
            f"({len(original_data):,} bytes)"
        )

        restored += 1

    print()
    print("===================================")
    print(f"Output : {output_root}")
    print(f"Parts  : {len(parts)}")
    print(f"Files  : {restored}")
    print("===================================")


def main():

    parser = argparse.ArgumentParser(
        description=(
            "Rebuild a folder from flattened "
            "TXT file(s)."
        )
    )

    parser.add_argument(
        "input",
        help="Main TXT file, e.g. dreamplace.txt"
    )

    parser.add_argument(
        "-o",
        "--output",
        help="Output folder"
    )

    args = parser.parse_args()

    input_file = Path(
        args.input
    )

    output = (
        Path(args.output)
        if args.output
        else input_file.with_suffix("")
    )

    rebuild_folder(
        str(input_file),
        str(output)
    )


if __name__ == "__main__":
    main()
