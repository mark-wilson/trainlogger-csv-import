from pathlib import Path
from datetime import datetime
import argparse
import csv
import random
import time

from playwright.sync_api import sync_playwright


# ------------------------------------------------------------
# Configuration
# ------------------------------------------------------------

SCRIPT_DIR = Path(__file__).resolve().parent

DEFAULT_INPUT = SCRIPT_DIR / "trainlogger-import.csv"
PROGRESS = SCRIPT_DIR / "trainlogger-progress.csv"
ERRORS = SCRIPT_DIR / "trainlogger-errors.csv"

PROFILE = Path.home() / ".trainlogger-playwright"

TRAINLOGGER_URL = "https://trainlogger.co.uk/submit"

MIN_DELAY = 2.0
MAX_DELAY = 5.0

INTERMEDIATE_LOCATION_TIMEOUT_MS = 1500
FINAL_LOCATION_TIMEOUT_MS = 4000
LOCATION_POLL_INTERVAL_MS = 150


# ------------------------------------------------------------
# Exceptions
# ------------------------------------------------------------

class LocationSelectionError(Exception):
    pass


class SubmissionVerificationError(Exception):
    pass


# ------------------------------------------------------------
# Command-line arguments
# ------------------------------------------------------------

parser = argparse.ArgumentParser(
    description="Import railway sightings from CSV into Trainlogger."
)

parser.add_argument(
    "--file",
    type=Path,
    default=DEFAULT_INPUT,
    help=(
        "Input CSV file. "
        "Defaults to trainlogger-import.csv beside this script."
    ),
)

parser.add_argument(
    "--limit",
    type=int,
    default=None,
    help="Maximum number of pending batches to process during this run.",
)

parser.add_argument(
    "--batch",
    type=int,
    default=None,
    help="Process one specific batch ID.",
)

parser.add_argument(
    "--check",
    action="store_true",
    help="Validate the input and report status without launching Chrome.",
)

parser.add_argument(
    "--dry-run",
    action="store_true",
    help=(
        "Populate Trainlogger forms but do not press Save or change "
        "progress/error files. Use with --batch or --limit."
    ),
)

args = parser.parse_args()


# ------------------------------------------------------------
# Command-line validation
# ------------------------------------------------------------

if args.batch is not None and args.limit is not None:
    parser.error("--batch and --limit cannot be used together.")

if args.check and args.dry_run:
    parser.error("--check and --dry-run cannot be used together.")

if args.dry_run and args.batch is None and args.limit is None:
    parser.error("--dry-run requires either --batch or --limit.")

if args.limit is not None and args.limit <= 0:
    parser.error("--limit must be greater than zero.")

if args.batch is not None and args.batch <= 0:
    parser.error("--batch must be greater than zero.")


# ------------------------------------------------------------
# Utility functions
# ------------------------------------------------------------

def normalise_text(value):
    if value is None:
        return ""

    return " ".join(str(value).strip().split())


def location_search_phrases(location):
    """
    Build progressively more specific search phrases.

    Examples:

      Locomotion, Shildon
          -> Locomotion
          -> Locomotion, Shildon

      Hampton-in-Arden
          -> Hampton
          -> Hampton-in-Arden

      Old Linslade
          -> Old
          -> Old Linslade

      Haddenham & Thame Parkway
          -> Haddenham
          -> Haddenham & Thame
          -> Haddenham & Thame Parkway

      Northampton & Lamport Railway - Pitsford & Brampton
          -> Pitsford
          -> Pitsford & Brampton
    """

    text = normalise_text(location)

    if " - " in text:
        text = text.split(" - ", 1)[1].strip()

    words = text.split()
    phrases = []

    if words:
        first_word = words[0]

        initial = first_word.strip(
            " ,.;:!?()[]{}"
        )

        if "-" in initial:
            initial = initial.split("-", 1)[0].strip()

        if initial:
            phrases.append(initial)

    for length in range(1, len(words) + 1):

        phrase_words = words[:length]

        if phrase_words[-1] == "&":
            continue

        phrase = " ".join(
            phrase_words
        ).strip()

        if phrase and phrase not in phrases:
            phrases.append(phrase)

    if not phrases:
        phrases.append(text)

    return phrases


def valid_date(value):
    try:
        datetime.strptime(
            value,
            "%Y-%m-%d"
        )
        return True

    except ValueError:
        return False


def valid_time(value):
    if not value:
        return True

    for fmt in (
        "%H:%M",
        "%H:%M:%S",
    ):

        try:
            datetime.strptime(
                value,
                fmt
            )
            return True

        except ValueError:
            pass

    return False


def count_sightings(numbers):
    return len([
        number.strip()
        for number in numbers.split(",")
        if number.strip()
    ])


# ------------------------------------------------------------
# Input CSV
# ------------------------------------------------------------

def load_input(path):
    if not path.is_absolute():
        path = (
            Path.cwd()
            / path
        ).resolve()

    if not path.exists():
        raise SystemExit(
            f"Input file not found:\n{path}"
        )

    required = {
        "batch",
        "date",
        "time",
        "location",
        "numbers",
    }

    rows = []
    validation_errors = []
    seen_batches = set()

    with path.open(
        "r",
        encoding="utf-8-sig",
        newline=""
    ) as f:

        reader = csv.DictReader(
            f
        )

        fields = set(
            reader.fieldnames or []
        )

        missing = required - fields

        if missing:
            raise SystemExit(
                "Input CSV is missing required column(s): "
                + ", ".join(
                    sorted(missing)
                )
            )

        for line_number, row in enumerate(
            reader,
            start=2
        ):

            batch_text = normalise_text(
                row.get("batch")
            )

            date = normalise_text(
                row.get("date")
            )

            sighting_time = normalise_text(
                row.get("time")
            )

            location = normalise_text(
                row.get("location")
            )

            numbers = normalise_text(
                row.get("numbers")
            )

            try:
                batch = int(
                    batch_text
                )

            except ValueError:
                validation_errors.append(
                    f"Line {line_number}: "
                    f"invalid batch '{batch_text}'"
                )
                continue

            if batch <= 0:
                validation_errors.append(
                    f"Line {line_number}: "
                    "batch must be a positive integer"
                )

            if batch in seen_batches:
                validation_errors.append(
                    f"Line {line_number}: "
                    f"duplicate batch {batch}"
                )

            seen_batches.add(
                batch
            )

            if not valid_date(
                date
            ):
                validation_errors.append(
                    f"Line {line_number}: "
                    f"invalid date '{date}'"
                )

            if not valid_time(
                sighting_time
            ):
                validation_errors.append(
                    f"Line {line_number}: "
                    f"invalid time '{sighting_time}'"
                )

            if not location:
                validation_errors.append(
                    f"Line {line_number}: "
                    "location is empty"
                )

            if not numbers:
                validation_errors.append(
                    f"Line {line_number}: "
                    "numbers is empty"
                )

            rows.append({
                "batch": batch,
                "date": date,
                "time": sighting_time,
                "location": location,
                "numbers": numbers,
                "sightings": count_sightings(
                    numbers
                ),
            })

    if validation_errors:

        print()
        print(
            "INPUT VALIDATION FAILED"
        )
        print(
            "======================="
        )

        for error in validation_errors:
            print(
                error
            )

        raise SystemExit(
            "\nNo data has been submitted."
        )

    return rows


# ------------------------------------------------------------
# Progress handling
# ------------------------------------------------------------

def load_completed_batches():
    completed = set()

    if not PROGRESS.exists():
        return completed

    with PROGRESS.open(
        "r",
        encoding="utf-8",
        newline=""
    ) as f:

        reader = csv.DictReader(
            f
        )

        if (
            not reader.fieldnames
            or "batch" not in reader.fieldnames
        ):
            raise SystemExit(
                "Progress file has no 'batch' column."
            )

        for row in reader:

            try:
                completed.add(
                    int(row["batch"])
                )

            except Exception:
                pass

    return completed


def progress_header():
    if PROGRESS.exists():

        with PROGRESS.open(
            "r",
            encoding="utf-8",
            newline=""
        ) as f:

            reader = csv.reader(
                f
            )

            return next(
                reader
            )

    return [
        "batch",
        "date",
        "time",
        "location",
        "sightings",
        "imported_at",
    ]


def record_success(item):
    new_file = not PROGRESS.exists()

    header = progress_header()

    values = {
        "batch": item["batch"],
        "date": item["date"],
        "time": item["time"],
        "location": item["location"],
        "sightings": item["sightings"],
        "source_rows": "",
        "imported_at": datetime.now().isoformat(),
    }

    with PROGRESS.open(
        "a",
        encoding="utf-8",
        newline=""
    ) as f:

        writer = csv.DictWriter(
            f,
            fieldnames=header
        )

        if new_file:
            writer.writeheader()

        writer.writerow({
            field: values.get(
                field,
                ""
            )
            for field in header
        })


# ------------------------------------------------------------
# Error handling
# ------------------------------------------------------------

def error_header():
    if ERRORS.exists():

        with ERRORS.open(
            "r",
            encoding="utf-8",
            newline=""
        ) as f:

            reader = csv.reader(
                f
            )

            return next(
                reader
            )

    return [
        "batch",
        "date",
        "time",
        "location",
        "numbers",
        "sightings",
        "stage",
        "error",
        "attempted_at",
    ]


def record_error(
    item,
    stage,
    error
):
    new_file = not ERRORS.exists()

    header = error_header()

    values = {
        "batch": item["batch"],
        "date": item["date"],
        "time": item["time"],
        "location": item["location"],
        "numbers": item["numbers"],
        "sightings": item["sightings"],
        "source_rows": "",
        "stage": stage,
        "error": str(
            error
        ),
        "attempted_at": datetime.now().isoformat(),
    }

    with ERRORS.open(
        "a",
        encoding="utf-8",
        newline=""
    ) as f:

        writer = csv.DictWriter(
            f,
            fieldnames=header
        )

        if new_file:
            writer.writeheader()

        writer.writerow({
            field: values.get(
                field,
                ""
            )
            for field in header
        })


# ------------------------------------------------------------
# Trainlogger location selection
# ------------------------------------------------------------

def autocomplete_snapshot(
    page
):
    """
    Take one instantaneous browser-side snapshot of the
    currently visible Trainlogger autocomplete suggestions.

    This avoids iterating Playwright locators while the site
    is replacing the autocomplete DOM.
    """

    return page.evaluate(
        """
        () => {
            const normalise = value =>
                (value || "")
                    .replace(/\\s+/g, " ")
                    .trim();

            return Array.from(
                document.querySelectorAll(
                    ".autocomplete-suggestion"
                )
            )
            .filter(el => {
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();

                return (
                    style.display !== "none" &&
                    style.visibility !== "hidden" &&
                    rect.width > 0 &&
                    rect.height > 0
                );
            })
            .map((el, index) => {
                let name = "";

                for (const node of el.childNodes) {
                    if (
                        node.nodeType === Node.TEXT_NODE &&
                        normalise(node.textContent)
                    ) {
                        name = normalise(node.textContent);
                        break;
                    }
                }

                return {
                    index,
                    name
                };
            });
        }
        """
    )


def click_autocomplete_index(
    page,
    index
):
    """
    Click the requested visible autocomplete suggestion using
    a fresh browser-side lookup.
    """

    clicked = page.evaluate(
        """
        index => {
            const visible = Array.from(
                document.querySelectorAll(
                    ".autocomplete-suggestion"
                )
            )
            .filter(el => {
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();

                return (
                    style.display !== "none" &&
                    style.visibility !== "hidden" &&
                    rect.width > 0 &&
                    rect.height > 0
                );
            });

            const el = visible[index];

            if (!el) {
                return false;
            }

            el.click();
            return true;
        }
        """,
        index
    )

    return bool(clicked)


def find_exact_location_match(
    page,
    wanted,
    timeout_ms
):
    """
    Poll browser-side DOM snapshots until the exact location
    appears or the timeout expires.

    Returns the visible suggestion index, or None.
    """

    deadline = time.monotonic() + (
        timeout_ms / 1000
    )

    while time.monotonic() < deadline:

        snapshot = autocomplete_snapshot(
            page
        )

        matches = [
            item
            for item in snapshot
            if (
                normalise_text(
                    item.get("name")
                ).casefold()
                == wanted.casefold()
            )
        ]

        if len(matches) > 1:

            raise LocationSelectionError(
                "Multiple exact Trainlogger "
                f"matches for '{wanted}'."
            )

        if len(matches) == 1:

            return matches[0]["index"]

        page.wait_for_timeout(
            LOCATION_POLL_INTERVAL_MS
        )

    return None


def select_location(
    page,
    location
):
    """
    Progressively search for the exact Trainlogger location.

    Intermediate phrases get a short timeout.
    The final phrase gets a longer timeout.

    Only an exact location match is selected.
    """

    wanted = normalise_text(
        location
    )

    place = page.locator(
        "#place"
    )

    phrases = location_search_phrases(
        location
    )

    for index, search in enumerate(
        phrases
    ):

        is_final = (
            index
            == len(phrases) - 1
        )

        timeout_ms = (
            FINAL_LOCATION_TIMEOUT_MS
            if is_final
            else INTERMEDIATE_LOCATION_TIMEOUT_MS
        )

        print()
        print(
            f"Location search text: "
            f"{search}"
        )

        place.click()
        place.fill("")

        place.press_sequentially(
            search,
            delay=100
        )

        match_index = find_exact_location_match(
            page,
            wanted,
            timeout_ms
        )

        if match_index is None:

            print(
                f"No exact match after "
                f"{timeout_ms / 1000:.1f}s."
            )

            continue

        print(
            f"Exact match found: "
            f"{wanted}"
        )

        clicked = click_autocomplete_index(
            page,
            match_index
        )

        if not clicked:

            print(
                "Autocomplete changed before it could "
                "be selected; retrying this search."
            )

            place.fill("")

            place.press_sequentially(
                search,
                delay=100
            )

            match_index = find_exact_location_match(
                page,
                wanted,
                timeout_ms
            )

            if match_index is None:

                print(
                    "Exact match disappeared during retry."
                )

                continue

            if not click_autocomplete_index(
                page,
                match_index
            ):

                continue

        page.wait_for_timeout(
            300
        )

        selected = normalise_text(
            place.input_value()
        )

        print(
            f"Selected location: "
            f"{selected}"
        )

        if (
            selected.casefold()
            != wanted.casefold()
        ):

            raise LocationSelectionError(
                "Autocomplete selected "
                f"'{selected}' instead of "
                f"'{wanted}'."
            )

        return

    raise LocationSelectionError(
        "No exact Trainlogger location match "
        f"for '{wanted}' after trying: "
        + ", ".join(phrases)
    )


# ------------------------------------------------------------
# Populate Trainlogger form
# ------------------------------------------------------------

def populate_form(
    page,
    item
):
    select_location(
        page,
        item["location"],
    )

    page.locator(
        "#date"
    ).fill(
        item["date"]
    )

    if item["time"]:

        page.locator(
            "#time"
        ).fill(
            item["time"][:5]
        )

    else:

        page.locator(
            "#time"
        ).fill(
            ""
        )

    obs_tag = page.locator(
        "#obs_tag"
    )

    obs_tag.click()

    obs_tag.press_sequentially(
        item["numbers"],
        delay=20,
    )

    obs_tag.press(
        "Tab"
    )

    page.wait_for_timeout(
        500
    )

    obs = page.locator(
        "#obs"
    )

    obs_value = obs.input_value()

    print(
        f"Underlying sightings value: "
        f"{obs_value!r}"
    )

    if not obs_value.strip():

        raise RuntimeError(
            "Trainlogger's underlying sightings "
            "field is empty."
        )


# ------------------------------------------------------------
# Prepare run
# ------------------------------------------------------------

entries = load_input(
    args.file
)

completed = load_completed_batches()

pending_overall = [
    item
    for item in entries
    if item["batch"] not in completed
]

selected = list(
    pending_overall
)


# ------------------------------------------------------------
# Select a specific batch
# ------------------------------------------------------------

if args.batch is not None:

    matching = [
        item
        for item in entries
        if item["batch"] == args.batch
    ]

    if not matching:

        raise SystemExit(
            f"Batch {args.batch} "
            "does not exist."
        )

    item = matching[0]

    if args.batch in completed:

        if args.check:

            print()
            print(
                "TRAINLOGGER IMPORT"
            )
            print(
                "=================="
            )
            print()
            print(
                f"Batch {args.batch}: "
                "already complete."
            )
            print()
            print(
                "Check complete. "
                "Chrome was not launched."
            )

            raise SystemExit(
                0
            )

        raise SystemExit(
            f"Batch {args.batch} "
            "is already complete."
        )

    selected = [
        item
    ]


# ------------------------------------------------------------
# Apply limit
# ------------------------------------------------------------

if args.limit is not None:

    selected = selected[
        :args.limit
    ]


# ------------------------------------------------------------
# Status
# ------------------------------------------------------------

print()
print(
    "TRAINLOGGER IMPORT"
)
print(
    "=================="
)
print()

print(
    f"Input batches:      "
    f"{len(entries)}"
)

print(
    f"Already completed:  "
    f"{len(completed)}"
)

print(
    f"Remaining overall:  "
    f"{len(pending_overall)}"
)

print(
    f"Pending this run:   "
    f"{len(selected)}"
)

print()


# ------------------------------------------------------------
# Check-only mode
# ------------------------------------------------------------

if args.check:

    if selected:

        if args.batch is not None:

            print(
                "Selected batch:"
            )

        else:

            print(
                "Pending batches:"
            )

        for item in selected[:10]:

            print(
                f"  {item['batch']}: "
                f"{item['date']} "
                f"{item['time']} "
                f"{item['location']}"
            )

        if (
            args.batch is None
            and len(selected) > 10
        ):

            print(
                f"  ... and "
                f"{len(selected) - 10} more"
            )

    else:

        print(
            "No batches remain pending."
        )

    print()
    print(
        "Check complete. "
        "Chrome was not launched."
    )

    raise SystemExit(
        0
    )


if not selected:

    print(
        "There are no batches "
        "to process."
    )

    raise SystemExit(
        0
    )


# ------------------------------------------------------------
# Browser automation
# ------------------------------------------------------------

with sync_playwright() as p:

    context = (
        p.chromium
        .launch_persistent_context(
            user_data_dir=str(
                PROFILE
            ),
            channel="chrome",
            headless=False,
            chromium_sandbox=True,
        )
    )

    page = context.pages[0]

    successful = 0
    skipped = 0
    dry_run_completed = 0

    try:

        for item in selected:

            print()
            print(
                "----------------------------------------"
            )

            print(
                f"Batch:     "
                f"{item['batch']}"
            )

            print(
                f"Date:      "
                f"{item['date']}"
            )

            print(
                f"Time:      "
                f"{item['time']}"
            )

            print(
                f"Location:  "
                f"{item['location']}"
            )

            print(
                f"Numbers:   "
                f"{item['numbers']}"
            )

            print(
                f"Sightings: "
                f"{item['sightings']}"
            )

            print(
                "----------------------------------------"
            )

            page.goto(
                TRAINLOGGER_URL
            )

            page.wait_for_load_state(
                "networkidle"
            )

            try:

                populate_form(
                    page,
                    item
                )

            except LocationSelectionError as error:

                if args.dry_run:

                    print()
                    print(
                        "DRY RUN LOCATION ERROR:"
                    )

                    print(
                        error
                    )

                    print(
                        "Nothing was submitted "
                        "or recorded."
                    )

                    skipped += 1

                    continue

                record_error(
                    item,
                    "location",
                    error,
                )

                skipped += 1

                print()
                print(
                    f"SKIPPED: batch "
                    f"{item['batch']}"
                )

                print(
                    "This batch remains pending."
                )

                continue

            if args.dry_run:

                dry_run_completed += 1

                print()
                print(
                    f"DRY RUN READY: batch "
                    f"{item['batch']}"
                )

                print(
                    "The form has been populated "
                    "but Save has NOT been clicked."
                )

                print(
                    "No progress or error files "
                    "have been changed."
                )

                input(
                    "\nInspect the form, then "
                    "press Enter to continue..."
                )

                continue

            save_button = page.locator(
                'input[type="submit"]'
                '[value="Save Your Sightings"], '
                'button:has-text("Save Your Sightings")'
            ).first

            print(
                f"Save button: "
                f"count={save_button.count()}, "
                f"visible={save_button.is_visible()}"
            )

            if (
                save_button.count() == 0
                or
                not save_button.is_visible()
            ):

                raise RuntimeError(
                    "Save Your Sightings "
                    "button was not available."
                )

            save_button.click()

            print(
                "Save clicked."
            )

            expected = item[
                "sightings"
            ]

            confirmation = page.get_by_text(
                f"You have added "
                f"{expected} sightings",
                exact=False,
            )

            try:

                confirmation.wait_for(
                    state="visible",
                    timeout=15000,
                )

            except Exception as error:

                record_error(
                    item,
                    "submission-verification",
                    (
                        "Expected confirmation "
                        f"for {expected} "
                        "sighting(s) was "
                        "not found."
                    ),
                )

                raise SubmissionVerificationError(
                    "Save was clicked but "
                    "the result could not "
                    f"be verified for batch "
                    f"{item['batch']}."
                ) from error

            record_success(
                item
            )

            successful += 1

            print(
                f"SUCCESS: batch "
                f"{item['batch']} — "
                f"{expected} sighting(s)"
            )

            delay = random.uniform(
                MIN_DELAY,
                MAX_DELAY,
            )

            print(
                f"Waiting "
                f"{delay:.1f} seconds..."
            )

            time.sleep(
                delay
            )


    except KeyboardInterrupt:

        print()
        print(
            "Import interrupted by user."
        )


    except SubmissionVerificationError as error:

        print()
        print(
            "IMPORT STOPPED:"
        )

        print(
            error
        )

        print()
        print(
            "Inspect Trainlogger before "
            "running the importer again."
        )


    finally:

        print()
        print(
            "=================="
        )
        print(
            "RUN COMPLETE"
        )
        print(
            "=================="
        )
        print()

        if args.dry_run:

            print(
                f"Dry-run forms populated: "
                f"{dry_run_completed}"
            )

            print(
                f"Dry-run location errors: "
                f"{skipped}"
            )

            print()
            print(
                "No sightings were submitted."
            )

        else:

            print(
                f"Successfully imported "
                f"this run: {successful}"
            )

            print(
                f"Skipped location errors "
                f"this run: {skipped}"
            )

            print()
            print(
                f"Progress file: "
                f"{PROGRESS}"
            )

            print(
                f"Error file: "
                f"{ERRORS}"
            )

        input(
            "\nPress Enter to close Chrome..."
        )

        context.close()
