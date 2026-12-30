"""Read one invoice and print what was found: python read_invoice.py samples/OL-2196.pdf"""
import sys
from pathlib import Path

from app import readers
from app.readers import page


def main(path):
    data = Path(path).read_bytes()
    reading = readers.read(data, page.pictures(data))
    if "packet" in reading:
        for part in reading["packet"]["parts"]:
            print(f"{part['kind']} {part['number'] or ''}: pages {part['pages']}")
        return
    print(f"{readers.METHOD[reading['method']]}\n")
    for name, field in reading["fields"].items():
        print(f"  {name:<10} {field['value']}{'' if field['sure'] else '   (unclear)'}")
    for line in reading["lines"]:
        print(f"  item       {line['qty']} x {line['item']} at {line['price']} = {line['amount']}")
    for note in reading["trail"]:
        print(f"\n{note}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    try:
        main(sys.argv[1])
    except (OSError, readers.BadFile) as error:
        sys.exit(str(error))
