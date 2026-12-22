---
name: coax-data-sources
description: "Coax sourcing rules, analog matching, dedupe, pin and shield type, cable standard, source URLs"
metadata:
  type: project
---

- Primary coax-cable suppliers: АМЭЛ, Kroks, gsm-repiteri; another supplier is an explicit exception. Retain referenced
  cables during cleanup.
- Resellers belong in «Поставщик», never «Производитель». Without a maker article, name connectors by type/angle/mount/cable;
  site numbers go to supplier articles.
- Prefer the maker's document; journal overwritten shop values → [[prod-reference-write]]. Never write applicators →
  [[terminals-and-applicators]].
- AMEL analogs require the same series, gender, angle/mount and cable or a true construction equivalent. RG-402 = UT141 =
  SF141 = SR141 = РК50-3-28/29; RG-405 = UT086 = SF085; EZ47 = UT047. RG-141 is not RG-402; RG-8X is not RG-8. No matching
  analog → leave the cell empty.
- Own-part specs first; reference values only from the matching AMEL analog group (worst КСВН, lowest maximum frequency) →
  [[coax-vswr-acceptance]]. RUICHI frequency sheets do not supply connector КСВН.
- **U.FL (Hirose) and MHF1/MHF4/IPEX (I-PEX) are different series** (owner 20.10): a dedupe or merge requires the same
  series, gender and angle; a shared supplier code or page is not enough.
- Depth: → [[coax-contact-depth]].

## «Тип пина» (owner 20.10) and «Тип экрана»
- Angled cable connector → «пайка внутри корпуса», never «обжим». Exception (25.10): FAKRA angled jacks whose centre pin is
  a separate part crimped before the cable goes in (Rosenberger 59K25H-1M4A4) → «обжим»; Amphenol FAKRA straight bulkhead
  2FA1 solders despite «Crimp» in its title.
- 2,92 / 3,5 mm on semi-rigid → «цанга». F-type and twist-on «под винт»: leave empty.
- A seller's «обжимной» is about the shield ferrule, not the pin: fill only from a statement about the centre contact.
- «Тип экрана» has only three values — обжим, пайка, прижим (накрутка, самообжим, корпус, компрессия = прижим).

## Cable «Стандарт» (owner 25.10)
- The general CONSTRUCTION standard of the cable's type (RG → MIL-DTL-17 slash sheet, D-FB → JIS C 3501, РК 50 → ГОСТ 11326),
  assigned by type; fire/eco standards (ГОСТ 31565, IEC 60332…, EN 50575, UL) do not go there; a proprietary type with none
  stays empty. Precedence: type sheet → category standard (IEC 61196-5 CATV
  trunk, -6 CATV drop, -8 semi-flexible tin-soaked braid, -9 flexible incl. foamed/LD-PTFE) → empty; never a general ТУ.
  Still empty: corrugated feeders, РК50-9/12/23.
  Each mapping needs a source, recorded in «Источник данных»; never invent a slash number.

## Sources
- `amel.ru/products/coaxial_connectors/<series>/`, `kroks.ru/shop/cable-rf`, `gsm-repiteri.ru/{cable,cable-75-om,cable-vegatel}`,
  `vegatel.ru`.
- Interface PDFs: `radiolab.ru/ru/attach_file/<series>radiolab.pdf`; `ruichi.ru/files/Datasheet-RUICHI_raz_<series>-<hash>.pdf`.
- `https://web.archive.org/web/<year>id_/<original-url>`; MIL-STD-348B:
  `https://everyspec.com/MIL-STD/MIL-STD-0300-0499/download.php?spec=MIL-STD-348B.051541.pdf`.
- `https://www.peigenesis.com/images/content/pei_tabs/amphenol/rf-series/connex/{mcx,mmcx,fme}.pdf`;
  `portal.powertec.com.au/equipment/rf-communications/rf-connectors/rf-connector-series/<series>`.
Research log: [docs/data/coax-sources-log.md](../../../docs/data/coax-sources-log.md). Related: [[module-reference-db]].
