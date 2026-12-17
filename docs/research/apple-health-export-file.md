# The file of "Export All Health Data": what is in the zip and in its XML

- Read on 2026-12-17. No real health export was opened or asked for; nothing about this project or
  its owner was sent anywhere.
- **Verified** = the source page was opened. The fetch tool returns extracts, so the quotes are the
  tool's. It proves what the source says, not what an iPhone does. **Excerpt** = only a search
  result's summary was seen. **Inferred** = concluded here.
- Apple publishes no description of the file. Nearly everything below comes from importers and
  their issues.

## Question

What is inside the file that the Health app's "Export All Health Data" produces, precisely enough to
write a streaming importer for `BodyMass`, `BodyFatPercentage`, `LeanBodyMass`, `Height`,
`RestingHeartRate`, `StepCount` and `ActiveEnergyBurned`?

P9.3 (`docs/tasks/P9.3-apple-health-export-import.md`) reads an uploaded zip in a background job. It
stores weights and the like as samples and steps and active energy as one total per day. The same
phone sends its last days by a Shortcut (P9.2, ADR 0049), and a sample that comes both ways should be
stored once, by its key of kind, second, value with two decimals and source name (ADR 0042).

| Point | Answer | How sure |
| --- | --- | --- |
| 1. Zip | Folder `apple_health_export/`. The main XML's name **changes with the phone's language**; the Turkish name was not found. Tell it by its root element. Up to 2.4 GB for the XML seen, ratio 8 to 31 | Name high; ratio medium (four files) |
| 2. XML | Attributes known from the DTD. The offset is the phone's **at the export**, not the measurement's. Units follow the user's display unit; energy can be `Cal`. Percentages are fractions | High; real lines for two of seven types only |
| 3. Repeats | A `Record` inside a `Correlation` also stands at the top level | High |
| 4. Malformed | iOS 16.0 and 16.1: broken DTD and a doubled attribute. Fixed in 16.2 | High; later versions: one weak claim |
| 5. Day totals | Adding everything up is far too high. Three methods in use, none measured on real data | Medium |
| 6. `sourceName` | Can hold U+00A0 and a curly apostrophe. Equality with a Shortcut's "Source": nobody shows it | **Open** |

## Findings

### 1. The zip

- **Members** on an English phone: `apple_health_export/export.xml`, `export_cda.xml`,
  `workout-routes/*.gpx`, `electrocardiograms/*.csv`
  ([encode-decode](https://encode-decode.com/apple-health-export-to-csv/), verified); clinical
  records too ([HealthLog](https://docs.healthlog.dev/guides/import-apple-health/), verified).
- **The main XML's name is translated.** All verified unless marked:

  | Language | Main XML | Source |
  | --- | --- | --- |
  | Norwegian | `eksport.xml` | [healthkit-to-sqlite 11](https://github.com/dogsheep/healthkit-to-sqlite/issues/11) |
  | Portuguese (Brazil) | `exportar.xml`, beside `export_cda.xml` | [apple-health-mcp 12](https://github.com/davidmosiah/apple-health-mcp/issues/12) |
  | Simplified Chinese | `导出.xml`, beside `导出_cda.xml` | [syntropy-health 96](https://github.com/EnriqueNeyra/syntropy-health/issues/96) |
  | Italian | `dati esportati.xml` | [apple-health-parser PR 61](https://github.com/alxdrcirilo/apple-health-parser/pull/61) |
  | Spanish, **sources conflict** | zip `exportar.zip` (healthkit-to-sqlite 11); `exportación.xml` (OwnHealth PR 150, excerpt, the page answered 404) | |
  | German, **sources conflict** | `Export.xml` ([Apple Community](https://communities.apple.com/de/thread/256220417)); `Exportieren.xml` (syntropy-health 96, named there as an example) | |
  | Traditional Chinese, Japanese | `輸出.xml`, `書き出し.xml` (named as examples in syntropy-health 96) | |
  | Turkish | not found | |

- A capital letter also occurs: `Export.xml` from iOS 26.5.2, while another user of the same version
  has `export.xml` ([apple-health-parser 40](https://github.com/alxdrcirilo/apple-health-parser/issues/40),
  verified).
- **The folder** was `apple_health_export/` in every listing seen, the Portuguese and Chinese ones
  included. No source shows a translated folder.
- A translated name can arrive in decomposed Unicode and without the zip's UTF-8 flag (OwnHealth PR
  150, excerpt), so comparing names is fragile even with a list of them (inferred).
- **How importers find the right file:** healthkit-to-sqlite looks for `<!DOCTYPE HealthData` or
  `<HealthData` at the start of each XML one folder deep (issue 11 and its
  [cli.py](https://raw.githubusercontent.com/dogsheep/healthkit-to-sqlite/main/healthkit_to_sqlite/cli.py),
  verified). syntropy-health does the same and skips `__MACOSX/` and `*_cda.xml`. Taking the zip's
  own name (apple-health-parser PR 61) fails once the user renames the zip (inferred).
- **Sizes:**

  | Zip | Unpacked | Ratio | Source (verified) |
  | --- | --- | --- | --- |
  | 5.5 MB | 109 MB (XML) | 20 | [tdda](https://www.tdda.info/in-defence-of-xml-exporting-and-analysing-apple-health-data), 2016 |
  | 72 MB | 644 MB (XML), one year | 9 | [applehealth2csv](https://github.com/muquit/applehealth2csv) |
  | 79 MB | 2.45 GB (whole folder) | 31 | [johngoldin](https://www.johngoldin.com/blog/apple-health-export/2020-02-apple-health-export1/index.en.html) |
  | about 270 MiB | about 2 GiB (XML) | 8 | [duckdb-healthkit-export](https://github.com/Mjboothaus/duckdb-healthkit-export) |
  | not given | 2,406,217,713 bytes XML + 1,191,212,717 bytes CDA | | apple-health-parser 40 |

  The ratios are computed here, of the whole zip; the XML member alone compresses better than a zip
  that also holds GPX files (inferred). A vendor says the zip is "30-40%" of the unpacked size
  ([aihealthexport](https://www.aihealthexport.com/guides/apple-health-xml-format), verified), which
  fits none of the measured files.
- **Bounds others chose:** zip up to 1 GiB and XML up to 4 GiB
  ([AppleHealthMonitorAnalyzer](https://github.com/MateuszMocarski/AppleHealthMonitorAnalyzer));
  zip up to 1.5 GB (HealthLog); upload up to 5 GiB
  ([open-wearables](https://openwearables.io/docs/api-reference/guides/apple-xml-import)). All
  verified. Others stop at 200 or 500 MB unpacked (excerpts), which refuses three of the files above.
- **Zip64: yes.** HealthLog reads exports "in the ZIP64 format" and once lost members of them;
  [Marrow](https://marrowhealthapp.com/apple-health-export-viewer) calls zip64 the format "Apple uses
  for big exports". Both verified. From which size on is not said. Compression is "method 0 (stored)
  or 8 (deflate)" (HealthLog).

### 2. The XML

- **Header:** an XML declaration, then an inline DTD of about 200 lines with a comment such as
  `<!-- HealthKit Export Version: 11 -->`, then
  ([test file of healthkit-to-sqlite](https://raw.githubusercontent.com/dogsheep/healthkit-to-sqlite/main/tests/export.xml),
  verified):

  ```xml
  <HealthData locale="en_US">
   <ExportDate value="2019-07-19 10:36:11 -0700"/>
  ```

- **`Record` in the DTD of version 11**
  ([copy by AlekSi](https://raw.githubusercontent.com/AlekSi/applehealth/main/healthkit11.dtd),
  verified): required are `type`, `sourceName`, `startDate`, `endDate`; optional are `unit`, `value`,
  `sourceVersion`, `device`, `creationDate`. The parts of that copy that were read declare elements and
  attributes only, no entities. The DTD "drifts by iOS version" (duckdb-healthkit-export, its
  DESIGN.md, verified).
- **Real lines** (tdda, verified; the source's name left out there):

  ```xml
  <Record type="HKQuantityTypeIdentifierHeight" sourceName="..." sourceVersion="9.2" unit="cm"
   creationDate="2016-01-02 09:45:10 +0100" startDate="2016-01-02 09:44:00 +0100"
   endDate="2016-01-02 09:44:00 +0100" value="194">
   <MetadataEntry key="HKWasUserEntered" value="1"/>
  </Record>
  <Record creationDate="2015-01-11 07:40:15 +0000" endDate="2015-01-10 13:39:35 +0000"
   sourceName="..." startDate="2015-01-10 13:39:32 +0000" type="HKQuantityTypeIdentifierStepCount"
   unit="count" value="4" />
  ```

  The order of the attributes is not fixed. For body fat only a made-up line was found: `unit="%"
  value="0.18"` ([open-wearables 1998](https://github.com/the-momentum/open-wearables/issues/1998)).
  **No raw line was found** for body mass, lean body mass, resting heart rate or active energy.
- **Dates** are `yyyy-MM-dd HH:mm:ss Z`, whole seconds, offset without a colon (DESIGN.md, verified;
  `strptime` with `%Y-%m-%d %H:%M:%S %z` in three importers).
- **The offset is that of the phone at the export.** "When I exported the data during Eastern Daylight
  Savings, all of the offsets appeared as -0400"
  ([johngoldin](https://www.r-bloggers.com/2020/02/apple-health-export-part-i-6/)). The same:
  [PortOS 22712](https://github.com/atomantic/PortOS/issues/22712),
  [health-export-lab](https://github.com/allenwang0/health-export-lab). The test file above fits: a
  sample of November 2016 has the `-0700` of the export in July 2019. All verified.
  - The moment is right, the written date need not be: a sample just after midnight in winter, exported
    in summer, or one from a journey can stand under the neighbouring day (inferred).
  - PortOS 22712: the same samples from two exports with different offsets counted twice there, because
    the text of the date was the key.
  - **Conflict:** encode-decode says times are "in the local time of the device when the value was
    recorded". It gives no evidence. The two tdda lines have different offsets in two winters; whether
    they come from one export is not said.
  - Some samples carry a zone of their own in a `MetadataEntry`
    ([open-health-sync PR 21](https://github.com/soma-intelligence/open-health-sync/pull/21) names
    `HKTimeZone`, verified); many step and energy samples do not (open-wearables 1779, excerpt).
- **Units** follow "the user's display unit"
  ([open-wearables PR 1965](https://github.com/the-momentum/open-wearables/pull/1965), verified), so kg
  or lb for masses; a file can hold both (health-md 453, verified, a plan for a guide).
  - **Energy can be `Cal`**, the large calorie: "1 Cal = 4184.0 J"
    ([Apple, largeCalorie](https://developer.apple.com/documentation/healthkit/hkunit/largecalorie()),
    verified). An importer that lowercased units read it as the small calorie and stored every value
    a thousand times too small
    ([open-health-sync PR 147](https://github.com/soma-intelligence/open-health-sync/pull/147),
    verified). `kcal` occurs too, and `kJ` is named in PR 1965.
  - Resting heart rate `count/min` and steps `count` (count/min seen on other heart rates; inferred).
- **Percentages are fractions** from 0 to 1 with `unit="%"`: open-wearables 1998 and
  [apple-health-fly-mcp PR 14](https://github.com/fjcabello/apple-health-fly-mcp/pull/14) (0.34 for
  34 %), verified; Apple's SDK header says the same of the unit
  ([HKUnit.h](https://raw.githubusercontent.com/theos/sdks/master/iPhoneOS10.3.sdk/System/Library/Frameworks/HealthKit.framework/Headers/HKUnit.h),
  "% (0.0 - 1.0)", verified).
- **Decimals:** every value seen has a point, for example `22.5312`, all from English-language files.
  Importers for many languages parse the value as a plain number and none was found to report a comma
  (inferred: always a point).

### 3. Nesting and repeats

- The DTD says it itself: "Any Records that appear as children of a correlation also appear as
  top-level records in this document" (AlekSi's copy, verified). A `Correlation` holds blood pressure
  or food; none of the seven types is known to stand in one (inferred).
- duckdb-healthkit-export reads top-level records only, "no double-count"; healthkit-to-sqlite counts
  the nested ones too (DESIGN.md, verified).
- A `Record` has `MetadataEntry` children or none. `value` and `unit` are optional in the DTD. Sleep
  has a word as its value (DESIGN.md). No case was found of one of the seven without a value.
- `Workout` holds `WorkoutStatistics` with sums of active energy. They are no `Record` and repeat what
  the records hold (inferred).
- **Real duplicates exist.** One owner found 42,364 doubled rows that differ only in `device`, mostly
  from other apps, "some from Watch and iPhone"
  ([johngoldin 2021](https://www.r-bloggers.com/2021/05/changes-in-apple-health-export/), verified).
- The same source: for workouts older than 90 days the export sums active energy over five minutes. Two
  exports of one day therefore hold different records, with the same sum (the sum is inferred).
- Resting heart rate usually has one value a day, its start just after midnight; a second one appears
  after a restart or a change of zone or clock (the same source). With a wrong zone it falls on the day
  before (inferred).

### 4. Malformed exports

| Fault | Versions | What the parser says |
| --- | --- | --- |
| Scrambled DTD | iOS 16.0, 16.1 (Export Version 12) | `syntax error: line 156, column 0` (Python); `ATTLIST: no name for Attribute` (libxml2) |
| `startDate` twice in `WorkoutStatistics`, the second meaning `endDate` | the same | a doubled attribute is not well-formed; stripping the DTD does not help |
| The character `\x0b` in a text | not said | not well-formed |

- Sources, verified: [healthkit-to-sqlite 24](https://github.com/dogsheep/healthkit-to-sqlite/issues/24),
  [qs_ledger 23](https://github.com/markwk/qs_ledger/issues/23),
  [Apple Developer Forums 714063](https://developer.apple.com/forums/thread/714063),
  [Simple-Apple-Health-XML-to-CSV](https://raw.githubusercontent.com/jameno/Simple-Apple-Health-XML-to-CSV/main/apple_health_xml_convert.py)
  (`\x0b`).
- **Fixed in iOS 16.2**
  ([johngoldin 2022](https://www.johngoldin.com/blog/apple-health-export/2022-10-ios16-breaks-export/)),
  Export Version 13 (qs_ledger 23). **Conflict:** a vendor of a rival product says iOS 17 to 27 have
  "DTD quirks" of their own, without an example
  ([healthexport.dev](https://www.healthexport.dev/blog/fix-apple-health-export-xml-parse-errors-complete-guide),
  verified).
- **Workarounds:** leave out everything from `<!DOCTYPE` to `]>` (Simple-Apple-Health-XML-to-CSV,
  qs_ledger); Apple Community's patch of the DTD plus `sed 's/startDate/endDate/2'`; lxml with
  `recover=True`, with a memory use of 5 to 10 GB for large files (healthexport.dev).
- **Python's own parser** does not fetch an external DTD or expand external entities. "Billion laughs"
  is closed from Expat 2.4.1 and the large-token attack from 2.6.0; the version is in
  `pyexpat.EXPAT_VERSION` ([Python 3.12](https://docs.python.org/3.12/library/xml.html), verified).
  Without the DTD no entity can be declared at all, so leaving it out settles both the fault and the
  entities (inferred).

### 5. From records to a day's total

- The file holds the raw records of every source. Apple's own statistics "automatically merge the data
  from all of your data sources"
  ([HKStatistics](https://developer.apple.com/documentation/healthkit/hkstatistics), verified); how, it
  does not say. For the Health app: "the data source at the top will take priority over others",
  manual entries first, then the iPhone, iPad and Watch, then apps
  ([Apple 108779](https://support.apple.com/en-us/108779), verified).
- **The user's order of sources is not in the file**
  ([krumjahn/applehealth](https://github.com/krumjahn/applehealth), verified).

| Method | Who | Error |
| --- | --- | --- |
| Add everything | naive importers | "2–3× the real value" ([PortOS 8450](https://github.com/atomantic/PortOS/issues/8450), one owner); 73 % too high (health-export-lab, synthetic data) |
| The one source with the largest sum of the day | [PortOS PR 8519](https://github.com/atomantic/PortOS/pull/8519), [openreadiness PR 5](https://github.com/imrajyavardhan12/openreadiness/pull/5) | Too low on a day split between devices (HS-PT-App PR 141, excerpt). Not measured |
| Per hour: the Watch if it has a record, otherwise the sum of the others | [f0rge PR 873](https://github.com/F0rge/f0rge/pull/873) | "coarser than Apple's"; not measured |
| By interval: sources in order (Watch, iPhone, apps); a lower one adds only the uncovered part, in proportion | encode-decode, [Marrow](https://marrowhealthapp.com/apple-health-duplicate-steps), krumjahn, health-export-lab | "close to what the Health app shows" (encode-decode). Exact on 20 of 20 synthetic files; "exactness on real exports is not measured" |

- The day's zone matters as much: in health-export-lab's synthetic data the days within 5 % of the
  right total rise from 92.6 to 99.2 % when local time is rebuilt.
- The largest single source is not a safe lower bound: where a source low in Health's order counted
  more than the top one, it is above Health's total (inferred; PortOS 8450 claims the opposite).
- **Order of the records: not documented anywhere.** Two cut-down test files stand grouped by type, and
  one of them in ascending time within a type
  ([tdda's sample](https://raw.githubusercontent.com/tdda/applehealthdata/master/testdata/export6s3sample.xml),
  verified). No importer was found that relies on it.
- Amount: one owner has 81,132 step records from the Watch and 158,903 from the iPhone (johngoldin
  2020); another has 4.3 million records in all (duckdb-healthkit-export).

### 6. `sourceName`

- The Watch's default name is `Apple Watch` with U+00A0 between the words, and so are names of the form
  "somebody's Apple Watch" (AppleHealthMonitorAnalyzer;
  [tools PR 131](https://github.com/mattppal/tools/pull/131); verified). A curly apostrophe U+2019
  stands in such names (an R tutorial, excerpt).
- `source_name` in `modules/apple_health/lines.py` already makes both kinds of space one: Python's
  `split()` counts U+00A0 as white space. It does not touch the apostrophe (read in the code).
- **Whether a Shortcut gives the same letters as the file: open.** The only project that asked left it
  unverified
  ([apple-health-export-mcp PR 23](https://github.com/chienchuanw/apple-health-export-mcp/pull/23)).
- Two further parts of the key are open in the same way: the digits (the file writes the stored value,
  a Shortcut perhaps the displayed one) and the second (a sample can have fractions of a second, which
  one way may cut and the other round).

## Open questions

Each can be settled by the owner with their own phone, without anybody else seeing the file: the names
from the zip's listing, the rest from single lines.

- **A. The Turkish name** of the main XML, of its CDA file and of the folder.
- **B. One raw line each** of body mass, lean body mass, body fat, resting heart rate and active energy:
  unit, number of decimals, decimal point on a phone with the region Türkiye.
- **C. The same weighing both ways:** its line in the file beside the line the Shortcut sends (P9.2's
  test). Compare source (letter for letter), value and second.
- **D. Ten days of steps and active energy** from the file, by each method of point 5, beside the Health
  app's own numbers; only means something with two devices. Nobody has published this.
- Not found: the size from which zip64 is used; the order of the records; a malformed file from iOS 17
  or later; whether old records keep the old name after a device is renamed.
- Not read: the Apple Community threads with the patch (254202523, 254441038), which redirect; the
  OwnHealth pull requests on translated names, which answered 404.

## Implications

### Product

1. **Daily totals from the file need a chosen method (P9.3, scope 2; ADR 0049 lets P9.3 revise the
   rule).** Never add the sources up. Options:
   - *Largest source per day:* one running sum per day, kind and source; needs no order and almost no
     memory; too low on days split between two devices.
   - *Per hour by priority:* the same with 24 times the sums; nearer, still simple.
   - *By interval:* nearest to Health; has to hold or store every interval, since the order of the
     records is unknown, and that works against the bound on memory.

   The last two need an order of sources, which the file does not hold, and have to tell a Watch by
   its name, which a user can change. No method has a measured error, so the web must not promise
   Health's number (P9.8).

### Backend

2. **Find the main XML by content, not by name; change scope 2 of the task spec**, which fixes
   `apple_health_export/export.xml`. Take the `.xml` members at most one folder deep, skip `__MACOSX/`
   and look in the first kilobytes for `<!DOCTYPE HealthData` or `<HealthData`; the CDA file has
   neither. Refuse none and more than one with different words. Test with `导出.xml`, `Export.xml` and a
   name without the UTF-8 flag.
3. **Read the member as a stream and unpack nothing to disk.** That removes path traversal and the disk
   space for 2 to 4 GB. Bounds as settings, counted on the bytes really read and not on the declared
   size: the XML at least 4 GiB (2.4 GB is real; 500 MB refuses real users), the upload about 1 GiB,
   and the ratio well above 31, for example 100. A low ratio refuses real files; the byte bound is the
   real protection. Test a zip64 file.
4. **Leave the DTD out before the parser sees it** (from `<!DOCTYPE` to `]>`, with a bound of, say,
   1 MB for the header), and use the standard library's parser. That reads iOS 16.0 and 16.1 headers and
   allows no entities. Options beside it: `defusedxml`, a new dependency (stop and ask), which does not
   repair the DTD; lxml with `recover`, also new, which hides damage and needs much memory. The doubled
   `startDate` still stops the parser at the first workout. Decide whether the import then fails as a
   whole with words that say "update iOS and export again", or keeps what it has read.
5. **Do not send the file's values through `read_amount`; extend `kinds.py` instead.** Read in the code:
   `read_amount` refuses `12.345` kcal as a number with two readings, rounds every record before a sum
   can be made, and lowercases the unit, so that `Cal` becomes `cal` and is refused. Here the point is
   always the decimal sign. Match `Cal` with its capital as 1 kcal, never take `cal` for it, multiply
   body fat by 100, and round only the day's sum. Count a unit that is not known; never guess it.
6. **Work out the day from the moment in the user's time zone, not from the written date.** The offset
   is that of the export, so two exports, one in summer and one in winter, put the same records on
   different days, and "the larger stays" would keep the wrong sums for good. Price: days spent in
   another zone are cut at home's midnight; the zone in the metadata would mend some of them, at more
   code. P9.2 takes the day the phone wrote, so the two sources can differ on such days. Test one set
   of records with two offsets: the second import changes nothing.
7. **Build the sample key with the existing `source_name` and `sample_key`.** Dates go through UTC there,
   so another offset does no harm, and U+00A0 is already handled. Do not promise that a sample that
   comes both ways is stored once until test C. A miss costs a second row at the same moment; the day's
   weight is its latest sample (ADR 0042), so it hardly moves. A looser match (same kind and second,
   value within 0.05, any source) would be a change of ADR 0042 and could join two real samples.
8. **Read only `Record` elements directly under `HealthData`**, and drop each element and its place in
   the root after use, or memory grows with the file. This skips the copies inside `Correlation` and
   the sums in `WorkoutStatistics`. Skip and count a record without a value. Drop exact repeats (same
   type, source, start, end and value, whatever `device` says) before summing. Test with the types
   mixed and the times out of order, since the order is unknown.

### Frontend

9. **The upload field (P9.8) takes any `.zip`**, not `export.zip`: the name is translated too
   (`导出.zip`, `exportar.zip`). Say that files of several hundred MB are normal, and give each refusal
   its own words: no Health file in the zip, too large, damaged (iOS 16.0 or 16.1).
10. **Never show or log a source name or a member name of the zip** in progress, errors or counts: a
    source can name a person, as in P9.2.
