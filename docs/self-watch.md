# Self-selected intraday monitoring

The shared watchlist at `/realtime/watchlist` is separate from the leader and
decision pools. Administrators can add up to 20 A-share codes, pause collection,
disable notifications, and remove entries. Viewers can inspect the list.

## Process boundaries

- The collector unions enabled watch codes with existing collection targets,
  without editing the immutable daily collection plan or expanding sector peers.
- The independent strategy process runs an isolated monitoring thread. It reads
  cached quotes and snapshots only; missing production candidate inputs do not
  stop this thread. A stopped/lost-owner strategy process cannot start new sends.
- Its SQLite state and bounded 200-alert history live in
  `WEB_DATA_DIR/self_watch.sqlite`, not the account database or formal signal queue.
- All results carry `source=self_watch`, `execution_allowed=false`; they never
  receive a formal confirmation status, order, or execution job. Watching a stock
  does not grant production strategy eligibility. If that stock independently
  qualifies in a production pool, its normal formal signal remains independent.

## Warning conditions

The initial version uses real collected snapshots, not historical minute points
or fabricated OHLC. At least six distinct source timestamps spanning 30 seconds
within the latest 75 seconds are required. No sampling gap may exceed 12 seconds.
Both source and receipt timestamps must be fresh, and the latest quote must match
the latest snapshot. Samples preceding subscription/reactivation are discarded.

The latest price must exceed yesterday's close and cumulative VWAP. The last two
distinct snapshots must exceed the earlier window's maximum price. Cumulative
volume and amount must be monotonic and the final interval must contain trades.
VWAP uses amount in yuan divided by volume in hands times 100. This is a price/
volume **warning**, not a production buy confirmation or an asserted volume surge.
There is no mandatory sector breadth gate or sector confirmation for this warning.

The trading calendar and separate morning/afternoon sessions are respected. Each
stock can enqueue only one warning per day. Unsent warnings expire after 90 seconds
or when disabled, removed, reactivated, or no longer strong; no delayed historical
warnings are sent. Delivery uses existing configured notification channels and
their endpoint deduplication. The title explicitly states this is not a formal buy.

## Activation

Deploy the updated Web, collector, and strategy code together and restart their
existing services. No additional systemd unit is needed. The strategy must be
started with its existing `--notifications` option to deliver real messages;
otherwise monitoring still runs without sends. Configured WeChat/Feishu channels
are reused, without any new credentials or paper-execution permissions.

Local Web alone exposes list management, but live assessment needs the collector,
Redis, and independent strategy process. Do not mistake an empty/stale cache for a
completed test of the live market chain. No historical market backfill is triggered.
