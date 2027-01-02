# The incentive mechanism

## What is bought

A web page that weighs less and is otherwise the same page. The buyer is anyone who runs a site whose visitors pay for data, wait on slow connections, or leave when a page is slow.

## What a miner sends

A bundle: `index.html` and its files. Any technique is allowed as long as the result passes. The miner locks one hash on chain per round, as a channel commitment. The hash covers a manifest with the miner's own hotkey, the round, and the digest of each answer.

## What a validator does

1. Reads the locks as they stood at the lock block. Anything written later is invisible.
2. Takes the hash of a block three later. From it, every validator derives the same three screens (one between 320 and 480 pixels wide, one up to 1000, one up to 1920) and the same walk through the page's own buttons, tabs, boxes and fields.
3. Opens the original and the answer in Chromium with no network, side by side, and requires all of this to match, on arrival and again after the walk:
   - the words, links, form fields, title, language and meta tags
   - what a screen reader would announce
   - the size of the page
   - how it looks, judged on the worst 8 by 8 pixel tile and not the average
4. Rejects an answer that carries more code than the original or mentions a server the original does not.
5. Weighs what passed: the bytes a visitor downloads, after Brotli, plus 300 bytes per request, averaged over the three screens.

There is no partial credit. An answer that is almost the same page earns nothing.

## What is paid

Each page has an equal share of the round.

    bar    = the lighter of the free tool's answer and the best answer from any earlier round
    gain   = log2(bar / bytes)
    payout = share x min(1, gain / 3)

One winner per page. The rest of the share goes to the subnet owner's UID, where the chain burns miner emission. Standing carries over between rounds at 0.8, so one lucky round does not decide a miner's income and an idle miner fades.

Three choices matter here:

- **The bar is a free tool.** Emission is not spent on what a site owner could do with one command.
- **The bar only goes down.** The same saving is never paid for twice. A page that has been squeezed dry pays nothing, so the subnet needs new pages, which is what customers bring.
- **Pay follows the logarithm.** Going from 400 KB to 200 KB is worth as much as going from 2 MB to 1 MB.

## Attacks

| Attack | Why it does not pay | Test |
|---|---|---|
| Register many UIDs | One winner per page, so extra entries add nothing | `test_more_registrations_never_earn_more` |
| Copy another miner's lock | The manifest names the maker's hotkey | `test_copying_someone_elses_lock_is_useless` |
| Copy last round's answer | It is the bar now, and matching the bar pays nothing | `test_round` |
| Shave a few bytes off a rival's answer | Within half a percent, the earlier lock wins | `test_shaving_a_few_bytes_...` |
| Swap the answer after seeing the checks | The digest no longer matches | `test_an_answer_cannot_be_swapped_after_the_lock` |
| Tune for the known checks | They come from a block that does not exist when answers are locked | `test_checks_depend_on_the_block_...` |
| Break the page at a size nobody tests | Every width from 320 to 1920 can be drawn | `test_every_width_...` |
| Send a screenshot, drop scripts, crush photos, change a digit, remove descriptions, host files elsewhere | Each fails a check | `test_cheats_are_rejected` |
| Point a validator at an internal address | Private addresses and redirects are refused | `test_private_addresses_are_refused` |

## What is not solved

- **Code that waits.** An answer could carry a script that misbehaves next month. The limit on code size and the ban on new servers narrow this, and every answer is public after the lock, but a customer should still review scripts before publishing. An optional rule, "scripts must be the original's", would close it at the cost of some savings.
- **Three screens and four actions are a sample.** A fault in a rarely used control can slip through one round. It is less likely to survive several, because the record is weighed again under new checks each round.
- **Pages must be frozen.** Live data, logins and payments are outside a bundle. The first customers are pages that are mostly the same for everyone: shops' product pages, articles, landing pages. Our four real pages were frozen without their scripts. Keeping a page's own scripts working inside a bundle is the next step.
- **Validators must run the same browser build.** Different builds draw text slightly differently. The version has to be pinned per subnet release.
