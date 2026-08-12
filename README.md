# Trainlogger CSV Import

An unofficial Python utility for importing UK railway sightings from a CSV file into [Trainlogger](https://trainlogger.co.uk/).

Trainlogger does not provide a bulk import facility, which can make moving historical sightings from another application or database impractical. This script uses [Playwright](https://playwright.dev/) to automate the normal Trainlogger web interface, entering sightings in much the same way as a user would.

It is designed to be cautious: imports can be checked or dry-run before submission, completed batches are tracked so an import can be resumed, and ambiguous location or submission failures are not silently ignored.

> **IMPORTANT** This is an unofficial community tool. It is not affiliated with, endorsed by, or supported by Trainlogger.

## How it works

The importer reads sightings from a simple CSV file containing:

``` text
batch,date,time,location,numbers
```

For each batch, it:

1.  Opens the Trainlogger sighting submission page in Google Chrome.
2.  Searches for the location using Trainlogger's autocomplete.
3.  Selects the exact matching Trainlogger location.
4.  Enters the date and time.
5.  Enters the vehicle number or numbers.
6.  Submits the sightings.
7.  Verifies that Trainlogger reports a successful submission.
8.  Records the batch as complete.

The script uses a persistent Chrome profile, so you can log into Trainlogger manually and your session will be reused on subsequent runs.

## Requirements

You will need:

-   Python 3
-   Google Chrome
-   A [Trainlogger](https://trainlogger.co.uk/) account
-   Playwright for Python

Install the Python dependency with:

``` bash
python3 -m pip install -r requirements.txt
```

The `requirements.txt` file included with this project specifies the required version of Playwright.

The script uses your installed copy of Google Chrome, so there is no need to install Playwright's bundled Chromium browser.

## Preparing the CSV file

Create a file named `trainlogger-import.csv` in the same directory as `trainlogger_import.py`.

The input file must contain these five columns:

``` csv
batch,date,time,location,numbers
```

An example is included in `examples/trainlogger-import-example.csv`.

``` csv
batch,date,time,location,numbers
1,2024-01-01,10:15,Crewe,"67009,90036"
2,2024-01-02,14:30,Sharnbrook,66618
3,2024-01-03,,Swanage Railway - Swanage,"34028 steam,30120 steam"
```

### CSV fields

#### `batch`

A unique positive integer identifying the batch.

Batch IDs allow the importer to keep track of completed entries and resume an interrupted import without starting again.

They would normally start at `1` and increase sequentially:

``` text
1
2
3
4
...
```

#### `date`

The sighting date in ISO format:

``` text
YYYY-MM-DD
```

For example:

``` text
2026-08-11
```

#### `time`

The sighting time in 24-hour format:

``` text
HH:MM
```

or:

``` text
HH:MM:SS
```

Time is optional, so the field may be left empty.

#### `location`

The exact location name used by Trainlogger.

For example:

``` text
Crewe
Sharnbrook
Swanage Railway - Swanage
Northampton & Lamport Railway - Pitsford & Brampton
```

The importer derives a suitable search term from the location and uses Trainlogger's autocomplete results to find it. It will only accept an exact location match.

If an exact match cannot be found, the batch is skipped rather than risking a sighting being recorded against the wrong location.

#### `numbers`

One or more vehicle identifiers in the format expected by Trainlogger.

Multiple sightings in the same batch should be separated by commas:

``` text
67009,90036,66221
```

Because commas are CSV delimiters, a field containing multiple numbers must be enclosed in straight double quotes:

``` csv
"67009,90036,66221"
```

Spreadsheet applications normally add these quotes automatically when exporting to CSV. If creating or editing the CSV manually, use ordinary straight quotes (`"`), not typographic or "smart" quotes (`“ ”`).

The importer does not translate or interpret vehicle identifiers. They must already follow Trainlogger's conventions.

For example, Trainlogger requires the word `steam` after steam locomotive numbers:

``` text
45379 steam
```

Refer to [Trainlogger](https://trainlogger.co.uk/) for its current guidance on entering different types of rolling stock.

## Checking an import

Before importing anything, check the CSV and current progress:

``` bash
python3 trainlogger_import.py --check
```

This validates the input file and reports the number of batches that are complete and pending.

Chrome is not launched and nothing is submitted.

## Performing a dry run

A dry run opens Chrome and populates the Trainlogger form but **does not press Save**:

``` bash
python3 trainlogger_import.py --dry-run --batch 1
```

You can inspect the populated form before closing the browser.

A dry run does not alter the progress or error files.

You can also dry-run several pending batches:

``` bash
python3 trainlogger_import.py --dry-run --limit 5
```

The script pauses after each one so you can inspect the form.

## Importing a single batch

To import one specific batch:

``` bash
python3 trainlogger_import.py --batch 1
```

If that batch has already been successfully imported, the script will refuse to submit it again.

## Importing several batches

To process the next 100 pending batches:

``` bash
python3 trainlogger_import.py --limit 100
```

Successfully completed batches are written to the progress file as the import proceeds.

If you interrupt the script and run it again later, completed batches are skipped automatically.

## Importing all remaining batches

Running the script without a batch or limit processes all remaining entries:

``` bash
python3 trainlogger_import.py
```

For large imports, using `--limit` and importing in manageable groups is recommended.

## Using a different CSV file

By default, the importer looks for `trainlogger-import.csv` in the same directory as `trainlogger_import.py`.

A different file can be specified with:

``` bash
python3 trainlogger_import.py --file my-sightings.csv
```

A relative path supplied with `--file` is resolved from the current working directory.

Options can be combined where appropriate:

``` bash
python3 trainlogger_import.py --file my-sightings.csv --check
```

or:

``` bash
python3 trainlogger_import.py --file my-sightings.csv --limit 100
```

`--batch` and `--limit` cannot be used together.

## Progress and resuming an import

After Trainlogger confirms a successful submission, the batch is recorded in `trainlogger-progress.csv` in the same directory as the script.

On future runs, any batch ID in this file is considered complete and is skipped.

This means an import can be stopped and resumed (e.g. to update problematic location entries) without having to edit the original CSV.

Do not delete the progress file until you are certain the import is complete.

## Errors

Location errors are recorded in `trainlogger-errors.csv` in the same directory as the script.

If Trainlogger cannot find an exact location match, the batch is skipped and remains pending. Other batches can continue to be processed.

This usually means the `location` value in the input CSV needs to be corrected to match Trainlogger.

After correcting the CSV, simply run the importer again. Because the failed batch was not added to the progress file, it will be attempted again.

### Ambiguous submissions

The importer treats submission failures differently from location failures.

If the script presses Save but cannot verify that Trainlogger accepted the sightings, it stops the import.

This is intentional. Continuing would risk submitting the same sightings twice if Trainlogger had actually accepted the request.

If this happens, check your Trainlogger account to determine whether the batch was saved before running the importer again.

## Command-line options

Run:

``` bash
python3 trainlogger_import.py --help
```

for the complete list of options.

The main options are:

| Option       | Purpose |
|--------------|---------|
| `--check`     | Validate the CSV and show import status without launching Chrome. |
| `--dry-run`   | Populate forms without submitting them. |
| `--batch N`   | Process a specific batch. |
| `--limit N`   | Process up to N pending batches. |
| `--file PATH` | Use a different input CSV. |

`--dry-run` must be used with either `--batch` or `--limit`.

## Browser profile

The importer creates a dedicated Playwright Chrome profile at:

``` text
~/.trainlogger-playwright
```

The first time Chrome opens, log into Trainlogger normally.

The login session is stored in this profile so subsequent runs can reuse it.

Do not publish, share, or commit this browser profile. It may contain authentication information associated with your Trainlogger account.

## Free and subscription accounts

The importer only interacts with the fields required for a standard Trainlogger sighting:

-   Location
-   Date
-   Time
-   Train sightings
-   Save Your Sightings

Additional fields that may be available to upgraded accounts are ignored.

## Limitations

This tool automates the Trainlogger website rather than using an API.

As a result:

- Changes to the Trainlogger website may break the importer;
- Locations must exist in Trainlogger and match its naming;
- Sightings must already use Trainlogger's expected format;
- Authentication is performed manually through Chrome;
- There is no guarantee that future versions of Trainlogger will remain compatible.

If something looks wrong, stop the import and use `--dry-run` with a single batch to investigate.

## Be considerate

Trainlogger is a third-party service and this script is not an official bulk-import facility.

The importer deliberately pauses between submissions. Please leave those delays in place and use sensible batch sizes.

Do not modify the script to send large numbers of rapid requests to Trainlogger.

## Disclaimer

Use this software at your own risk.

Although the importer contains checks intended to reduce the risk of incorrect or duplicate submissions, browser automation can fail in unexpected ways. You are responsible for checking your input data and the resulting sightings in your Trainlogger account.

## Support

This project is provided as-is. I developed it for my own use and have made it available in case it is useful to others, but I am unable to provide support for installation, configuration or troubleshooting.

Bug reports and contributions are welcome via GitHub, but I cannot guarantee that issues will be investigated or resolved. If you want to adapt or extend the importer for your own needs, you are welcome to fork the project and develop it further.

## Development

This project was developed by [Mark Wilson](https://www.markwilson.co.uk/) with assistance from ChatGPT. ChatGPT was used to help design, write, debug and refine the Python code and documentation.

The importer has been used to migrate a real-world historical dataset of 8,777 batches into Trainlogger, including continuous import runs lasting several hours.

During larger import runs, it typically processed around 500–550 batches per hour (approximately 6–7 seconds per batch). Actual performance will depend on network conditions and Trainlogger response times.

## Licence

This project is licensed under the MIT License. See [LICENSE](LICENSE) for details.
