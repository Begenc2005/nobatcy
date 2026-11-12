# Deferred features

Things that were deliberately left out of the current version and may be added later.

## Market: detecting the act of stealing

Today the market mode alerts on *who* a person is and *where* they are: watch-listed people, staff-only zones and
waiting too long in a zone. It does not recognise the movement of hiding a product.

- **Concealment gesture detection.** A pose/action model that flags "product goes into a pocket or bag" as a
  "please check" alert. Needs a pose model, an action classifier trained on footage from the customer's own cameras,
  and a review step for false alarms. No ready-made open model is reliable enough to ship as is.
- **Leaving without passing the checkout.** A rule across several cameras: seen at shelves, then at the exit, never in
  a checkout zone. Needs zones drawn inside the picture (polygons) and a link between the same person on different
  cameras (the face identity for known people, body re-identification for unknown ones).

## Passport and ID capture

Today a reader that types the MRZ lines like a keyboard (USB HID or serial) fills the form automatically.

- **Reading the MRZ from a photo** (webcam or assigned camera): needs an OCR step for the two MRZ lines.
- **Device SDKs** for full-page readers that also deliver the portrait and chip data: one adapter per vendor SDK,
  once the reader model is chosen.

## Other ideas

- Door, lock or siren control when a rule fires (relay / access-control integration).
- Zones as polygons inside one camera picture, instead of one zone per camera.
- A Windows engine build on the TensorRT-RTX provider, which builds its engines in seconds instead of minutes.
