# Vattenfall Price (Home Assistant custom component)

This custom component fetches quarter-hour electricity prices from the Vattenfall selfservice API and exposes:

- Latest quarter-hour price
- Next quarter-hour price

## Install

1. Copy `custom_components/vattenfall_price` into your Home Assistant `custom_components/` folder.
2. Restart Home Assistant.
3. Add integration: **Vattenfall Price**.
4. Fill in:
  - `Customer ID`
  - `Password`
5. If your account has multiple premises, select the premise in the next step.

## Notes

- The integration calls:
  - `resolution=QuarterHour`
  - `measurementType=ElectricityPrice`
- Poll interval can be changed in integration options (default 300 seconds).
- The integration handles login and session cookies automatically.
