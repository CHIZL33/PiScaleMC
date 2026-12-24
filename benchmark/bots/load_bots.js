#!/usr/bin/env node
'use strict';

/**
 * PiScaleMC Mineflayer Load-Test Bot Runner
 *
 * Spawns 1-60 offline-mode Java bots from a separate LAN PC (do NOT run on the Pi 5!).
 * Supports --host, --port, --count, --mode idle|explore|smp, --ramp-ms,
 * --duration-sec, --prefix, --version, --out, and --dry-run.
 *
 * Outputs structured JSON stats:
 *   latency_ms (avg, p50, p95, max), disconnects, chunks_loaded, peak_online
 */

const fs = require('node:fs');
const path = require('node:path');

function parseArgs(argv) {
  const opts = {
    host: '127.0.0.1',
    port: 25565,
    count: 10,
    mode: 'smp',
    rampMs: 350,
    durationSec: 120,
    prefix: 'piscale_bot_',
    version: false, // false = auto-detect in mineflayer
    out: null,
    dryRun: false,
    help: false,
  };

  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    const next = () => {
      if (i + 1 >= argv.length) throw new Error(`Missing value for ${arg}`);
      i += 1;
      return argv[i];
    };
    switch (arg) {
      case '--host': opts.host = next(); break;
      case '--port': opts.port = Number(next()); break;
      case '--count': opts.count = Number(next()); break;
      case '--mode': opts.mode = String(next()).toLowerCase(); break;
      case '--ramp-ms': opts.rampMs = Number(next()); break;
      case '--duration-sec': opts.durationSec = Number(next()); break;
      case '--prefix': opts.prefix = next(); break;
      case '--version': opts.version = next(); break;
      case '--out': opts.out = next(); break;
      case '--dry-run': opts.dryRun = true; break;
      case '-h':
      case '--help': opts.help = true; break;
      default:
        throw new Error(`Unknown option: ${arg}`);
    }
  }

  if (!Number.isInteger(opts.port) || opts.port < 1 || opts.port > 65535) {
    throw new Error(`Invalid --port: ${opts.port}`);
  }
  if (!Number.isInteger(opts.count) || opts.count < 1 || opts.count > 60) {
    throw new Error(`Invalid --count: ${opts.count} (must be integer 1-60)`);
  }
  if (!['idle', 'explore', 'smp'].includes(opts.mode)) {
    throw new Error(`Invalid --mode: ${opts.mode} (expected idle|explore|smp)`);
  }
  if (!Number.isFinite(opts.rampMs) || opts.rampMs < 0) {
    throw new Error(`Invalid --ramp-ms: ${opts.rampMs}`);
  }
  if (!Number.isFinite(opts.durationSec) || opts.durationSec < 1) {
    throw new Error(`Invalid --duration-sec: ${opts.durationSec}`);
  }
  return opts;
}

function printHelp() {
  console.log([
    'Usage: node load_bots.js [options]',
    '',
    'Options:',
    '  --host <addr>          Server host/IP (default: 127.0.0.1)',
    '  --port <num>           Server port (default: 25565)',
    '  --count <1-60>         Number of bots to spawn (default: 10)',
    '  --mode idle|explore|smp  Bot behavior profile (default: smp)',
    '  --ramp-ms <ms>         Delay between staggered joins (default: 350)',
    '  --duration-sec <sec>   Test duration before graceful quit (default: 120)',
    '  --prefix <str>         Username prefix (default: piscale_bot_)',
    '  --version <mcVer>      Minecraft version override (default: auto)',
    '  --out <path.json>      Write JSON summary report to file',
    '  --dry-run              Validate args and print plan without connecting',
    '  -h, --help             Show this help message',
  ].join('\n'));
}

function percentile(values, pct) {
  if (!values.length) return 0;
  const sorted = values.slice().sort((a, b) => a - b);
  if (sorted.length === 1) return sorted[0];
  const rank = (pct / 100) * (sorted.length - 1);
  const lo = Math.floor(rank);
  const hi = Math.ceil(rank);
  if (lo === hi) return sorted[lo];
  const w = rank - lo;
  return sorted[lo] * (1 - w) + sorted[hi] * w;
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function buildSummary(opts, stats, startedAt, endedAt) {
  const lat = stats.latencies;
  const avg = lat.length ? lat.reduce((a, b) => a + b, 0) / lat.length : 0;
  return {
    schema_version: 1,
    started_at: startedAt.toISOString(),
    ended_at: endedAt.toISOString(),
    duration_sec: Number(((endedAt - startedAt) / 1000).toFixed(2)),
    target: {
      host: opts.host,
      port: opts.port,
      requested_bots: opts.count,
      mode: opts.mode,
      ramp_ms: opts.rampMs,
    },
    peak_online: stats.peakOnline,
    spawned_total: stats.spawned,
    disconnects: stats.disconnects,
    errors: stats.errors.slice(0, 20),
    chunks_loaded: stats.chunksLoaded,
    latency_ms: {
      samples: lat.length,
      avg: Number(avg.toFixed(1)),
      p50: Number(percentile(lat, 50).toFixed(1)),
      p95: Number(percentile(lat, 95).toFixed(1)),
      max: Number((lat.length ? Math.max(...lat) : 0).toFixed(1)),
    },
  };
}

function writeSummary(opts, summary) {
  const text = JSON.stringify(summary, null, 2);
  console.log('\n=== PiScaleMC Load Bot Summary ===');
  console.log(text);
  if (opts.out) {
    const outPath = path.resolve(opts.out);
    fs.mkdirSync(path.dirname(outPath), { recursive: true });
    fs.writeFileSync(outPath, `${text}\n`, 'utf8');
    console.log(`Wrote summary to ${outPath}`);
  }
}

function attachBehavior(bot, mode, rngState) {
  if (mode === 'idle') return null;

  const intervalMs = mode === 'explore' ? 900 : 1800;
  let step = 0;

  return setInterval(() => {
    if (!bot || !bot.entity) return;
    step += 1;
    // Reset previous movement controls cleanly
    bot.clearControlStates();

    if (mode === 'explore') {
      // Steady outward exploration & jumping to stress chunk loading/sending
      const yaw = ((rngState.baseYaw + (step % 12) * 0.12) % (Math.PI * 2));
      bot.look(yaw, 0, true).catch(() => {});
      bot.setControlState('forward', true);
      if (step % 3 === 0) bot.setControlState('sprint', true);
      if (step % 5 === 0) bot.setControlState('jump', true);
    } else {
      // 'smp': alternating walk, strafe, look, occasional jump/swing
      const action = (step + rngState.offset) % 6;
      if (action === 0 || action === 1) {
        bot.setControlState('forward', true);
      } else if (action === 2) {
        bot.setControlState('left', true);
      } else if (action === 3) {
        bot.setControlState('right', true);
      } else if (action === 4) {
        bot.setControlState('jump', true);
        if (typeof bot.swingArm === 'function') bot.swingArm('right');
      } else {
        const yaw = Math.random() * Math.PI * 2;
        bot.look(yaw, (Math.random() - 0.5) * 0.6, true).catch(() => {});
      }
    }
  }, intervalMs);
}

async function main() {
  let opts;
  try {
    opts = parseArgs(process.argv.slice(2));
  } catch (err) {
    console.error(`[load-bots][ERROR] ${err.message}`);
    process.exitCode = 1;
    return;
  }

  if (opts.help) {
    printHelp();
    return;
  }

  if (opts.dryRun) {
    console.log(JSON.stringify({ dry_run: true, config: opts }, null, 2));
    return;
  }

  let mineflayer;
  try {
    mineflayer = require('mineflayer');
  } catch (_err) {
    console.error(
      '[load-bots][ERROR] Missing dependency "mineflayer". Run:\n' +
      '  cd benchmark/bots && npm install'
    );
    process.exitCode = 1;
    return;
  }

  const startedAt = new Date();
  const stats = {
    spawned: 0,
    online: 0,
    peakOnline: 0,
    disconnects: 0,
    chunksLoaded: 0,
    latencies: [],
    errors: [],
  };

  const bots = [];
  const timers = [];
  let shuttingDown = false;

  const shutdown = (reason) => {
    if (shuttingDown) return;
    shuttingDown = true;
    console.log(`\n[load-bots] Shutting down (${reason})...`);
    for (const t of timers) clearInterval(t);
    for (const b of bots) {
      try {
        b.clearControlStates();
        b.quit('benchmark_complete');
      } catch (_ignore) {
        // Already disconnected
      }
    }
    const endedAt = new Date();
    const summary = buildSummary(opts, stats, startedAt, endedAt);
    writeSummary(opts, summary);
    setTimeout(() => process.exit(0), 300).unref();
  };

  process.on('SIGINT', () => shutdown('SIGINT'));
  process.on('SIGTERM', () => shutdown('SIGTERM'));

  const endTimer = setTimeout(() => shutdown('duration_reached'), opts.durationSec * 1000);
  endTimer.unref();

  console.log(
    `[load-bots] Launching ${opts.count} bot(s) -> ${opts.host}:${opts.port} ` +
    `(mode=${opts.mode}, ramp=${opts.rampMs}ms, duration=${opts.durationSec}s)`
  );

  for (let idx = 1; idx <= opts.count; idx += 1) {
    if (shuttingDown) break;
    const username = `${opts.prefix}${String(idx).padStart(2, '0')}`;
    const botOpts = {
      host: opts.host,
      port: opts.port,
      username,
      auth: 'offline',
    };
    if (opts.version) botOpts.version = opts.version;

    const bot = mineflayer.createBot(botOpts);
    bots.push(bot);

    let isOnline = false;
    const markOnline = () => {
      if (!isOnline) {
        isOnline = true;
        stats.online += 1;
        stats.spawned += 1;
        if (stats.online > stats.peakOnline) stats.peakOnline = stats.online;
      }
    };
    const markOffline = () => {
      if (isOnline) {
        isOnline = false;
        stats.online = Math.max(0, stats.online - 1);
      }
    };

    bot.once('spawn', () => {
      markOnline();
      const behavior = attachBehavior(bot, opts.mode, {
        baseYaw: (idx / opts.count) * Math.PI * 2,
        offset: idx,
      });
      if (behavior) timers.push(behavior);
    });

    bot.on('chunkColumnLoad', () => {
      stats.chunksLoaded += 1;
    });

    bot.on('end', () => {
      markOffline();
      if (!shuttingDown) stats.disconnects += 1;
    });

    bot.on('error', (err) => {
      stats.errors.push(`${username}: ${err.message}`);
    });

    // Sample player ping every 5s
    const pingTimer = setInterval(() => {
      if (isOnline && bot.player && typeof bot.player.ping === 'number' && bot.player.ping >= 0) {
        stats.latencies.push(bot.player.ping);
      }
    }, 5000);
    pingTimer.unref();
    timers.push(pingTimer);

    if (opts.rampMs > 0 && idx < opts.count) {
      await sleep(opts.rampMs);
    }
  }
}

main().catch((err) => {
  console.error(`[load-bots][FATAL] ${err.message}`);
  process.exitCode = 1;
});
