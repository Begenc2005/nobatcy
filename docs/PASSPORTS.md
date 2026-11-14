# Passports and ID cards

The person form fills itself from the machine-readable zone (MRZ) of a passport, ID card or visa
(TD3, TD2, TD1, MRV-A, MRV-B). There are four ways for a document to get in; use whichever your reader offers.

| Your reader | What to do |
| --- | --- |
| Types like a keyboard (most swipe readers, USB HID) | Nothing. Pass the document at any time: the console shows "Passport read" and offers a new person. In the person form you can also click the passport box first. |
| Serial reader (COM port, also USB "virtual COM") | Settings > Passport reader > pick the port and the speed. The reader must be plugged into the computer the **engine** runs on. |
| Full-page reader or scanner with its own software | Let that software save each scan as a picture (JPG, PNG, BMP, TIFF) or the MRZ as a .txt file into a folder, and enter the folder in Settings > Passport reader. The folder is on the engine's computer (a network share works). |
| No reader at all | In the person form: "Photograph the passport" (PC camera) or "Passport picture from a file" (scanner, phone photo). |

A read that arrives from a serial reader or the watched folder is shown to every signed-in Admin and Super Admin.
Reads are kept in memory for 15 minutes and are never written to disk; only what you save in the person form is stored.

## The portrait

When a picture of the document is available (folder, camera, file), "Use the photo in the passport" adds the printed
portrait as a face sample. A printed portrait is small and carries security print, so add a live photo as well when
the person is present - recognition is better with it.

## How reliable is it

- Numbers and dates carry check digits. The form says "Passport read" only when every check digit fits and the dates
  are real dates. Misreads between look-alike characters (O/0, I/1, S/5, B/8 ...) are corrected only when the check
  digit leaves exactly one possibility.
- Names carry no check digit. Always compare the name with the document.
- On 34 real specimen documents (the public PassportEye test set, many of them small or poor scans) 33 zones were
  found and 29 read with all check digits correct; of the 19 good-quality documents in that set, all 19.
- The picture should show the whole page, sharp, without glare, with the MRZ at least about 600 pixels wide.
  A 1080p webcam with the passport filling most of the picture is enough. Any rotation is fine.
- An expired document is marked.

## Checking a reader or a scan from the command line

```
"C:\Program Files\Face Recognition\engine\fr-engine-cli.exe" read-passport C:\path\to\scan.jpg
```

prints the fields that were read (`valid` tells whether all check digits fit).

## What needs a vendor SDK

The chip (RFID), UV and IR images and other security checks of full-page readers are only available through each
manufacturer's SDK and are not supported.
