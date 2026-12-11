# Google Sheets

The optional Google Sheets client uses a service account. To configure it, enable
the Google Sheets API for the account's project and share the spreadsheet with
the service account's email address.

Set `SQUID_GOOGLE_CREDENTIALS_FILE` to the service-account JSON file path, or
supply the JSON in `SQUID_GOOGLE_CREDENTIALS_JSON`. Pass the resulting
`GoogleConfig` to `squid.core.google.interface.Connection`. Its `get()` method
returns a gspread client.
