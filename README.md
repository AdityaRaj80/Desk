# Invoice Desk

Invoice Desk takes a vendor's invoice from email, reads it, checks it against the company's records and gives a decision with the reason. All companies, people and accounts in it are invented, and no money ever moves.

![An invoice on hold because its bank account is different](docs/screens/invoice.png)

> **This repo has selected parts of the project.** It holds the working invoice reader, its tests and a few samples. The decision rules, the web app, the email part and the assistant are in a private repo. I can show the full code on request.

## How it works

```mermaid
flowchart LR
    A[Email or upload] --> B[Read the invoice]
    B --> C[Check it against the records]
    C --> D[Decision with the reason]
    D --> E[Approved]
    D --> F[Needs approval]
    D --> G[On hold]
    D --> H[Rejected]
```

1. **Read:** it tries the cheapest way first. That is the PDF's own text, then OCR for scans, then AI for handwriting and unusual layouts.
2. **Check:** fixed rules compare the invoice with vendors, purchase orders, goods received and earlier invoices.
3. **Decide:** each decision shows the reason, the evidence and the next step.

**AI only reads. Fixed rules make every decision**, so the same values always get the same answer.

## Results

I tested the full app on 46 made-up invoices: new layouts, bad scans, phone photos and deliberate traps.

| | Result |
|---|---|
| Bad invoices approved | 0 of 25 |
| Good invoices handled correctly | 21 of 21 |
| Key values read correctly | 51 of 51 |
| Invoices read without AI | 23 of 46 |

I made the invoices and chose the cases, so this is not an accuracy rate for real vendors.

## Built with

- **Server:** Python, FastAPI and SQLite, running on AWS with Caddy for HTTPS
- **Reading:** pdfplumber, pypdfium2 and RapidOCR, with Gemini and Groq for AI reading
- **Assistant:** a Claude chat assistant you can type or talk to. It asks for a clear yes before anything that matters.
- **Pages:** plain HTML, CSS and JavaScript
- **Tests:** about 300 automatic tests in the full project. The 23 for the reader are here.

## Try the reader

```bash
pip install -r requirements.txt
python read_invoice.py samples/OL-2196.pdf    # a digital PDF
python read_invoice.py samples/JP-5503.pdf    # a scan, read by OCR
python -m pytest -q
```

It needs no AI key. To read handwriting, copy `.env.example` to `.env` and add a Gemini or Groq key.

| File | What it does |
|---|---|
| `app/readers/` | Reads an invoice: text, OCR, AI, and files that hold several documents |
| `app/pdf.py`, `app/pdf_work.py` | Open PDFs in separate helpers with a time and memory limit, so a hostile file can't stop the app |
| `app/maker.py` | Makes sample invoices as clean PDFs, scans or phone photos |
| `read_invoice.py` | Reads one file and prints what it found |

## More screens

**Every invoice and its decision**

![The list of invoices](docs/screens/invoices.png)

**Each step runs live**

![An invoice being checked](docs/screens/live.png)

---

Built by Aditya Raj. The code is here to view. Please ask before reusing it.
