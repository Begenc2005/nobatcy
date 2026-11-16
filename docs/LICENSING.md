# Licences

The engine runs only with a licence made for the computer it is installed on. Without one the console shows the
licence screen and nothing else; the installer and the program can be handed out freely, they are useless without
a licence.

## How a licence is sold

1. The customer installs the program. The first screen shows the **request code** of that computer (a long text
   starting with `FRQ2-`; *Copy* or *Save as file*). They send it to you.
2. You open **Licence Studio** - `FaceRecognition-LicenceStudio.exe` on Windows or `FaceRecognition-LicenceStudio.apk`
   on Android (release "Vendor tools") - paste the request code, enter the customer, the term (1 month, 6 months,
   1 year, lifetime or any end date), optionally the site type and the number of cameras, and press *Make licence*.
3. You send the licence text (or the `.frlic` file) to the customer. They paste it on the licence screen and press
   *Activate*. No internet connection is needed at any point.

## Licence Studio

- The first time, it asks for `license_private.pem` (choose the file or paste its contents) and a PIN of at least
  6 characters. The key is then stored on that device only, encrypted with the PIN (scrypt + AES-256-GCM); the file
  itself is not needed there any more. Five wrong PINs make every further try wait longer.
- It locks itself after 5 minutes without use; on Android also as soon as you leave the app. Android does not back
  up its data, and screenshots of it are blocked.
- *Issued* lists every licence made on that device, can copy or send a licence again and export the list as CSV.
- Windows saves licence files into `Documents\Face Recognition Licences`; Android sends them to any app (mail,
  Telegram, WhatsApp ...).
- The app works fully offline. Each build is checked against the engine: a licence it makes is installed by the
  real engine code, which gets the key of the models out of it.
- The command-line tool `tools/license_tool.py` stays in the repository for scripts and for `encrypt-models`.

In Server / Station mode only the server needs a licence; stations are free.

## How the request code is made

1. **Eight readings** are taken from the computer: motherboard UUID, motherboard serial number, system id
   (Windows MachineGuid), processor, graphics card(s), memory modules (size, serial and part numbers), system disk
   (model and serial number), and the make and model of the computer.
2. **Seed and scrypt.** Each reading is combined with a secret seed built into the program and run through scrypt
   (a slow, memory-hard function; N = 4096, r = 8). Four bytes of each result are kept. The readings themselves
   never leave the computer, cannot be recovered from the results, and cannot be computed without the seed.
3. **Packed.** The eight results, a mark that says whether the computer is a virtual machine, the time and the
   computer's name are put together.
4. **Encrypted for you alone.** The program makes a fresh X25519 key pair, combines it with your public key (ECDH),
   derives a one-time key with HKDF-SHA256 and encrypts the pack with ChaCha20-Poly1305. Only your private key can
   open it; a single wrong character makes it invalid.
5. **Written in base32** with the prefix `FRQ2-`. Because of the fresh key pair the code looks different each time
   the program starts, although it always opens to the same identity.

The licence tool opens the code with your private key, shows the computer's name and whether it is a virtual
machine, and signs a licence that holds those eight results.

## Which computer a licence fits

Every reading has a weight (UUID 4, board serial 3, system id 2, processor 2, disk 2, graphics 1, memory 1, model 1).
A licence fits when the motherboard is the same and at least 70 % of the weight matches. More memory, another
graphics card, or Windows reinstalled on a new disk keep the licence. Another computer does not fit, and neither
does this computer's disk put into another computer.

## Virtual machines

A copy of a virtual machine is the same computer to every possible check. The program therefore recognises virtual
machines (VMware, VirtualBox, Hyper-V, KVM/QEMU, Xen, Parallels, cloud servers) and a normal licence does not run
on one - also when a licensed disk is later moved into a virtual machine. The tool tells you when a request comes
from a virtual machine; tick *Allow a virtual machine* only for customers you accept that risk for.

## The models are encrypted

The model files (`fr-models.zip`, `fr-models-ultra.zip`) are encrypted with AES-256-GCM. The key is not in the
program and not on the customer's disk: every licence carries it, locked to that licence and that computer, and
the engine decrypts the models in memory only while the licence is valid. Removing the licence check from the
program does not help - without a valid licence there is nothing to open the models with. The key comes out of
your private key file, so one file is all you keep. (If you ever change the private key, the models have to be
encrypted again with `FaceRecognition-LicenseTool.exe encrypt-models` and shipped with the new build.)

## What the engine checks, and when

- **Signature.** A licence is signed with your private key (Ed25519). The program holds only the public key: it can
  check a licence but nobody can make one or change a date in one.
- **Computer.** The licence names the computer by the eight results above.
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
- Someone who owns a valid licence and takes the program apart can get at the model key that their licence
  carries. TensorRT also keeps compiled engines of the models in its cache folder; they only run on that kind
  of graphics card.
- Virtual machines are recognised by their usual marks; a deliberately disguised one can escape that.
- Command line on the customer's computer: `fr-engine-cli license` shows the request code and the licence state,
  `fr-engine-cli license --install file.frlic` installs a licence.
