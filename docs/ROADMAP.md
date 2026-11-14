# What is in, what is not

## Added in 0.3.0 (these were on the deferred list before)

- **Reading a passport from a picture.** Any camera, scanner or full-page reader that produces a picture works:
  the engine finds the machine-readable zone, reads it and verifies it with the check digits. See
  [PASSPORTS.md](PASSPORTS.md).
- **Passport readers without a vendor SDK.** Keyboard-type readers, serial (COM port) readers and readers whose
  own software saves scans into a folder are all picked up. The printed portrait can be used as a face sample.
- **Market: leaving without passing a checkout.** Zones have a kind (sales floor, checkout, exit) and a visitor is
  followed from one camera to the next by their face.
- **Market: hiding gesture.** A body-pose model watches sales-floor cameras for a hand that reaches out and is then
  tucked away at the body.

## Limits you should know about

- **The hiding gesture is an attention aid, not a theft detector.** It sees body pose only. It cannot tell a product
  slipped into a jacket from a phone put back into a pocket, and it does not see what is in the hand. It was checked
  for sanity on public CCTV clips only (see below); it has never been measured on the cameras of a real shop. Start
  with the "medium" sensitivity, look at the pictures of the alerts for a week, and turn it up, down or off.
  - Sanity check: 24 two-second public clips (320x240), highest sensitivity: 1 of 12 theft clips and 0 of 12 normal
    clips were flagged. The clips are too short and too small to say more than "it stays quiet on ordinary shoppers".
  - A real theft detector needs an action model trained on labelled footage from the customer's own cameras.
- **The exit rule follows faces.** A visitor whose face is not seen at the checkout or at the exit cannot be followed
  (cameras must face the people, not their backs). Someone who buys nothing and leaves also raises the alert - that
  is what the rule says; a guard decides.
- **Zones are one per camera.** Zones drawn as polygons inside one picture are not supported.
- **Passport chip (RFID) reading is not supported**, and neither are functions only a vendor SDK offers (UV / IR
  checks, chip portrait). The MRZ and the printed portrait are read from the visible-light picture.
- **Names in the MRZ have no check digit.** Numbers and dates are verified, names cannot be. The console asks to
  check the fields, and marks reads from small pictures (under 12 pixels per character) as "read with errors".
- **The engine speaks plain HTTP.** In Server / Station mode keep the engine and the stations on a trusted network
  segment (or a VPN); the traffic between them, including video and sign-in tokens, is not encrypted.

## Ideas for later

- Door, lock or siren control when a rule fires (relay / access-control integration).
- Zones as polygons inside one camera picture.
- HTTPS for the engine with a certificate the stations trust.
- A Windows engine build on the TensorRT-RTX provider, which builds its engines in seconds instead of minutes.
- Vendor SDK adapters (chip reading, UV / IR) once a reader model is chosen.
