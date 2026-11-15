# Licences

The engine runs only with a licence made for the computer it is installed on. Without one the console shows the
licence screen and nothing else; the installer and the program can be handed out freely, they are useless without
a licence.

## How a licence is sold

1. The customer installs the program. The first screen shows the **machine code** of that computer
   (28 characters, for example `K7QFA-2M3XH-...`). They send it to you.
2. You open **FaceRecognition-LicenseTool.exe** (release "Vendor tools"), choose your private key file, paste the
   machine code, enter the customer name and the term (1 month, 6 months, 1 year, lifetime, or any end date) and
   press *Make licence*. Optionally fix the site type (hotel / market) and the number of cameras.
3. You send the licence text (or the `.frlic` file) to the customer. They paste it on the licence screen and press
   *Activate*. No internet connection is needed at any point.

The tool keeps a register of every licence it makes in `licenses.csv` next to the key file.

In Server / Station mode only the server needs a licence; stations are free.

## What the engine checks, and when

- **Signature.** A licence is signed with your private key (Ed25519). The program holds only the public key: it can
  check a licence but nobody can make one or change a date in one.
- **Computer.** The licence names the computer: motherboard UUID, Windows machine id, processor and board serial
  (or system disk). A new disk or a reinstalled Windows keeps the licence; another computer, or a disk cloned into
  another computer, does not match.
- **All the time.** The licence is judged again every 15 seconds while the engine runs. An engine that is never
  switched off stops on the day its licence ends: cameras disconnect, nothing is recognised or added.
- **The clock cannot be turned back.** While running, the engine measures time with the steady clock of the
  computer, which ignores changes of the date. The latest time ever seen is stored encrypted, on disk and in the
  database. Starting with an earlier date than that is refused ("The date of this computer is wrong") until the
  date is right again. If a customer's clock really was wrong in the future, issue them a new licence: installing
  it clears the lock.
- **After the end** of a licence the stored records can still be looked at, so customers are not locked out of
  their own data; everything else needs a new licence. 14 days before the end the console shows a reminder.

## The private key

`license_private.pem` is the only thing that can make licences.

- Keep it on your own computer and in one offline backup. Never send it to a customer, never put it in the
  repository (it is listed in `.gitignore`).
- If it is lost, no new licences can be made until a new program version with a new key is shipped
  (`FaceRecognition-LicenseTool.exe keygen`, then the printed public key goes into
  `engine/fr_engine/license.py`, `PUBLIC_KEYS` - old and new key can both be listed there).
- If it leaks, anyone can make licences: replace the key the same way and remove the old one from `PUBLIC_KEYS`.

## Moving a customer to another computer

Issue a new licence for the new machine code. The old licence keeps working on the old computer until its end
date - an offline licence cannot be recalled. For customers you do not fully trust, sell terms rather than lifetime.

## Limits

- Protection that works without internet can be removed by someone who takes the program apart and patches it.
  The licence stops ordinary copying and sharing; it is not unbreakable.
- A copy of a virtual machine is the same computer as far as the machine code can tell.
- Command line on the customer's computer: `fr-engine-cli license` shows the machine code and the licence state,
  `fr-engine-cli license --install file.frlic` installs a licence.
