#!/usr/bin/env python3

import argparse
import base64
from pathlib import Path


MAX_SIZE = 100 * 1024 * 1024  # 100 MiB

FILE_START = "========== FILE ==========\n"
DATA_START = "========== DATA ==========\n"
FILE_END = "========== END FILE ==========\n"


def is_binary(data: bytes) -> bool:
    if b"\x00" in data:
        return True

    try:
        data.decode("utf-8")
        return False
    except UnicodeDecodeError:
        return True


def make_header(path, file_type, chunk_index, total_chunks):
    return (
        f"========== FILE ==========\n"
        f"PATH: {path.as_posix()}\n"
        f"TYPE: {file_type}\n"
        f"CHUNK: {chunk_index}/{total_chunks}\n"
        f"========== DATA ==========\n"
    ).encode("utf-8")


def make_footer():
    return FILE_END.encode("utf-8")


def split_bytes(data: bytes, max_payload_size: int):
    if not data:
        return [b""]

    return [
        data[i:i + max_payload_size]
        for i in range(0, len(data), max_payload_size)
    ]


def get_part_path(output: Path, index: int):
    if index == 0:
        return output

    return output.parent / (
        f"{output.stem}_{index:03d}{output.suffix}"
    )


class PartWriter:

    def __init__(self, output: Path, max_size: int):
        self.output = output
        self.max_size = max_size
        self.part_index = 0
        self.file = None
        self.size = 0

        self.open_part()

    def open_part(self):
        if self.file:
            self.file.close()

        path = get_part_path(
            self.output,
            self.part_index
        )

        path.parent.mkdir(
            parents=True,
            exist_ok=True
        )

        self.file = path.open(
            "wb"
        )

        self.size = 0

        print(f"\n[PART] {path}")

    def new_part(self):
        self.part_index += 1
        self.open_part()

    def write_block(self, block: bytes):
        # If current part already contains something and
        # this block doesn't fit, start another part.
        if (
            self.size > 0
            and self.size + len(block) > self.max_size
        ):
            self.new_part()

        self.file.write(block)
        self.file.flush()

        self.size += len(block)

    def close(self):
        if self.file:
            self.file.close()
            self.file = None


def flatten_folder(
    folder_path,
    output_path,
    include_binary,
    max_size
):
    folder = Path(folder_path).resolve()
    output = Path(output_path).resolve()

    if not folder.is_dir():
        raise ValueError(
            f"Folder does not exist: {folder}"
        )

    files = sorted(
        p for p in folder.rglob("*")
        if p.is_file()
    )

    writer = PartWriter(
        output,
        max_size
    )

    processed = 0
    skipped = 0

    for file_path in files:

        # Don't include output TXT files if they are
        # inside the folder being flattened.
        try:
            file_path.resolve().relative_to(
                output.parent
            )

            if file_path.resolve() == output:
                continue

        except ValueError:
            pass

        relative_path = file_path.relative_to(
            folder
        )

        data = file_path.read_bytes()

        binary = is_binary(data)

        if binary and not include_binary:
            print(
                f"[SKIP] {relative_path} "
                "(binary / non-UTF-8)"
            )
            skipped += 1
            continue

        # --------------------------------------------------------
        # Convert original data into the representation stored
        # inside TXT.
        # --------------------------------------------------------
        if binary:
            file_type = "BASE64"

            encoded = base64.b64encode(
                data
            )

        else:
            file_type = "UTF-8"

            # Important:
            # Store UTF-8 as raw UTF-8 bytes.
            # This allows us to split at ANY byte boundary
            # and rebuild the exact original bytes.
            encoded = data

        # --------------------------------------------------------
        # Calculate how much payload can fit in a part.
        #
        # Header/footer size depends slightly on chunk number,
        # so we calculate chunks first and then adjust if needed.
        # --------------------------------------------------------

        # First determine a conservative payload size.
        #
        # This is intentionally slightly smaller than 100 MiB
        # to leave room for metadata.
        conservative_payload = max_size - 4096

        if conservative_payload <= 0:
            raise ValueError(
                "max_size is too small"
            )

        chunks = split_bytes(
            encoded,
            conservative_payload
        )

        # --------------------------------------------------------
        # Recalculate using actual chunk metadata.
        # --------------------------------------------------------
        # The conservative split already guarantees that a chunk
        # is small enough. We simply emit it.
        # --------------------------------------------------------

        total_chunks = len(chunks)

        print(
            f"[FILE]  {relative_path} "
            f"({len(data):,} bytes, "
            f"{total_chunks} chunk(s))"
        )

        for index, chunk in enumerate(
            chunks,
            start=1
        ):

            header = make_header(
                relative_path,
                file_type,
                index,
                total_chunks
            )

            footer = make_footer()

            block = (
                header
                + chunk
                + b"\n"
                + footer
            )

            # In the extremely unlikely case that metadata
            # pushes the block over max_size, reduce the chunk.
            if len(block) > max_size:

                allowed = (
                    max_size
                    - len(header)
                    - len(footer)
                    - 1
                )

                # Rebuild this chunk with the smaller payload.
                # This case is rare because of the 4096-byte
                # safety margin above.
                raise RuntimeError(
                    f"Chunk unexpectedly exceeds "
                    f"max size for {relative_path}. "
                    f"Increase safety margin."
                )

            writer.write_block(
                block
            )

        processed += 1

    writer.close()

    print()
    print("===================================")
    print(f"Folder  : {folder}")
    print(f"Output  : {output}")
    print(f"Parts   : {writer.part_index + 1}")
    print(f"Files   : {processed}")
    print(f"Skipped : {skipped}")
    print("===================================")


def main():

    parser = argparse.ArgumentParser(
        description=(
            "Flatten a folder into TXT file(s), "
            "including chunking individual large files."
        )
    )

    parser.add_argument(
        "folder",
        help="Folder to flatten"
    )

    parser.add_argument(
        "-o",
        "--output",
        help="Output TXT file. Default: <folder>.txt"
    )

    parser.add_argument(
        "--binary",
        action="store_true",
        help=(
            "Include binary / non-UTF-8 files "
            "using Base64"
        )
    )

    parser.add_argument(
        "--max-size",
        type=int,
        default=100,
        help="Maximum TXT part size in MiB (default: 100)"
    )

    args = parser.parse_args()

    folder = Path(args.folder)

    output = (
        Path(args.output)
        if args.output
        else folder.parent / (
            f"{folder.name}.txt"
        )
    )

    flatten_folder(
        str(folder),
        str(output),
        args.binary,
        args.max_size * 1024 * 1024
    )


if __name__ == "__main__":
    main()
