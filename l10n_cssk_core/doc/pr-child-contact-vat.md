# Adding a contact under a company fails on the company's VAT

## Summary

- Creating a person under a company copied the company's IČ DPH onto the contact and `base_vat` rejected the create.
- The error named the new contact and, when the company had no country, quoted the generic `CC##` format.
- `l10n_cssk_core` 18.0.1.18.0 skips that re-check for a copied Czech or Slovak number. The company itself is still validated, and the message then shows the country the checksum used.

## What happened

On a company contact, **Add** a new contact (a person). Saving raised:

```
The VAT number [SK9998887770] for partner [co] does not seem to be valid.
Note: the expected format is 'CC##' (CC=Country Code, ##=VAT Number)
```

`co` is the new contact, not the company. The number is the company's IČ DPH. The contact was created as a person, and the VAT was copied onto it. The save was rolled back.

Reproduced on **Helpdesk Demo Silver s.r.o.** (`SK9998887770`, no country). The same number fails the Slovak checksum (`stdnum.sk.dph`: invalid check digit).

## Cause

`vat` is a commercial field. `res.partner._commercial_sync_from_company` copies it from the company onto a contact that is not its own commercial entity. `base_vat.check_vat` then validates that copy and builds the message from `commercial_partner_id.country_id`. With no country, the hint falls back to `CC##`, even though the `SK` prefix already selected the Slovak check.

The contact has nothing to correct. The same class of problem is already handled for the IČO in this module: a commercial field synced onto children must not be reported as the contact's own number.

## Fix

In `l10n_cssk_core` (depends on `base_vat`):

- A contact whose `vat` is only the company's Czech or Slovak number is not re-checked.
- Saving the company with an invalid number is still refused. If the company has no country, an `SK` or `CZ` prefix selects that country's example format (`SK2022749619` / the Czech example) instead of `CC##`.
- A contact that stores a different number is still checked.
- A non-CZ/SK number keeps core's re-check on the child.

## Test plan

- [ ] `TestCsskCommercialVat` in `l10n_cssk_core` (5 tests, `anno_test`, 0 failed).
- [ ] Company with `SK9998887770` and no country: add a contact named `co`. It saves as a person and keeps `SK9998887770`.
- [ ] Creating or editing that company with the same number is still refused, and the message cites `SK2022749619`.
- [ ] A contact with its own different IČ DPH is still refused.
- [ ] A person under a German company with an invalid VAT is still refused.
