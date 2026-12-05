#!/usr/bin/env node
/**
 * instinct.mjs — iMessage-only CLI wrapper for /instinct.
 *
 * Mechanical I/O only: delegates probe, read, and send to sibling
 * scripts/imsg-bridge.sh, and exposes whoami for diagnostics.
 * Every judgment call lives in ../SKILL.md.
 *
 * Verbs:
 *   whoami
 *   probe [--db PATH] [--contact-handle HANDLE]
 *   read  [--theirs] [--limit N] [--since ROWID] [--db PATH] [--contact-handle HANDLE]
 *   send  --file PATH [--dry-run] [--db PATH] [--contact-handle HANDLE]
 */

import fs from 'node:fs';
import { fileURLToPath } from 'node:url';
import { execFileSync } from 'node:child_process';
import os from 'node:os';
import path from 'node:path';

function die(msg, code = 2) {
  process.stderr.write(`instinct: ${msg}\n`);
  process.exit(code);
}

function expandHome(p) {
  if (!p) return p;
  if (p === '~') return os.homedir();
  if (p.startsWith('~/')) return path.join(os.homedir(), p.slice(2));
  return p;
}

/**
 * Resolve the real on-disk path of this module so symlinked installs
 * (e.g. ~/.agents/skills/instinct/scripts/instinct.mjs) locate sibling
 * imsg-bridge.sh and trigger IS_MAIN reliably.
 */
function thisModuleRealPath() {
  const loaded = fileURLToPath(import.meta.url);
  try {
    return fs.realpathSync(loaded);
  } catch {
    return loaded;
  }
}

function resolveBridgePath() {
  const override = (process.env.INSTINCT_IMSG_BRIDGE || '').trim();
  if (override) return expandHome(override);
  return path.join(path.dirname(thisModuleRealPath()), 'imsg-bridge.sh');
}

function resolveConfigFile() {
  const override = (process.env.INSTINCT_CONFIG_FILE || '').trim();
  if (override) return expandHome(override);
  return path.join(os.homedir(), '.config', 'instinct', 'config.json');
}

/**
 * Resolve the configured peer handle.
 * Precedence: INSTINCT_IMSG_CONTACT env var (if non-empty) > config.json imsg_contact > unset.
 * Never returns a hardcoded handle; callers fail closed when null.
 */
function resolveContact() {
  const configFile = resolveConfigFile();
  const envContact = (process.env.INSTINCT_IMSG_CONTACT || '').trim();
  if (envContact) {
    return { contact: envContact, source: 'env', configFile };
  }
  if (fs.existsSync(configFile)) {
    try {
      const data = JSON.parse(fs.readFileSync(configFile, 'utf8'));
      const val = data && typeof data === 'object' ? data.imsg_contact : null;
      if (typeof val === 'string' && val.trim()) {
        return { contact: val.trim(), source: 'config', configFile };
      }
    } catch (err) {
      process.stderr.write(`instinct: warning: failed to read ${configFile}: ${err.message}\n`);
    }
  }
  return { contact: null, source: 'unset', configFile };
}

function validateTransport() {
  const raw = (process.env.INSTINCT_TRANSPORT || '').trim().toLowerCase();
  if (!raw || raw === 'imessage') return 'imessage';
  if (raw === 'whatsapp') {
    die('WhatsApp transport was removed; /instinct is iMessage-only', 2);
  }
  die(`INSTINCT_TRANSPORT must be 'imessage' (WhatsApp transport was removed), got '${raw}'`, 2);
}

function parseCli(argv) {
  const first = argv[0];
  if (!first) return { verb: 'whoami', opts: {} };
  if (first === '--help' || first === '-h' || first === 'help') {
    return { verb: 'help', opts: {} };
  }
  if (first.startsWith('-')) {
    die(`expected verb before option '${first}'; use whoami | probe | read | send`, 2);
  }

  const verb = first;
  const opts = {
    theirs: false,
    dryRun: false,
    limit: null,
    since: null,
    file: null,
    db: null,
    contactHandle: null,
  };

  const rest = argv.slice(1);
  for (let i = 0; i < rest.length; i += 1) {
    const flag = rest[i];
    const needVal = () => {
      if (i + 1 >= rest.length || rest[i + 1] === '') {
        die(`option ${flag} requires a value`, 2);
      }
      i += 1;
      return rest[i];
    };

    switch (flag) {
      case '--theirs':
        opts.theirs = true;
        break;
      case '--dry-run':
        opts.dryRun = true;
        break;
      case '--limit':
        opts.limit = needVal();
        break;
      case '--since':
        opts.since = needVal();
        break;
      case '--file':
        opts.file = needVal();
        break;
      case '--db':
        opts.db = needVal();
        break;
      case '--contact-handle':
        opts.contactHandle = needVal();
        break;
      default:
        die(`unknown arg '${flag}'`, 2);
    }
  }
  return { verb, opts };
}

function printUsage() {
  process.stdout.write(
    [
      'Usage: instinct.mjs <verb> [options]',
      '',
      'Verbs (iMessage-only):',
      '  whoami',
      '  probe  [--db PATH] [--contact-handle HANDLE]',
      '  read   [--theirs] [--limit N] [--since ROWID] [--db PATH] [--contact-handle HANDLE]',
      '  send   --file PATH [--dry-run] [--db PATH] [--contact-handle HANDLE]',
      '',
    ].join('\n')
  );
}

function runBridge(bridge, verb, opts, contact) {
  if (process.platform !== 'darwin') {
    die(`iMessage is macOS-only (got ${process.platform}); route via SSH to a Mac`, 3);
  }
  if (!fs.existsSync(bridge)) {
    die(`iMessage bridge not found at ${bridge}`, 3);
  }

  const args = [verb];
  if (opts.dryRun) args.push('--dry-run');
  if (opts.file) args.push('--file', opts.file);
  if (opts.limit !== null) args.push('--limit', String(opts.limit));
  if (opts.since !== null) args.push('--since', String(opts.since));
  if (opts.theirs || (verb === 'read' && process.env.INSTINCT_READ_THEIRS === '1')) {
    args.push('--theirs');
  }
  if (opts.db) args.push('--db', opts.db);
  if (opts.contactHandle) args.push('--contact-handle', opts.contactHandle);

  const childEnv = { ...process.env };
  if (contact) {
    childEnv.INSTINCT_IMSG_CONTACT = contact;
  } else {
    delete childEnv.INSTINCT_IMSG_CONTACT;
  }

  try {
    execFileSync(bridge, args, { stdio: 'inherit', env: childEnv });
  } catch (err) {
    process.exit(typeof err.status === 'number' ? err.status : 1);
  }
}

function main() {
  validateTransport();
  const { verb, opts } = parseCli(process.argv.slice(2));
  if (verb === 'help') {
    printUsage();
    return;
  }

  const bridge = resolveBridgePath();
  const { contact, source, configFile } = resolveContact();

  if (verb === 'whoami') {
    if (opts.contactHandle && contact && opts.contactHandle !== contact) {
      die(
        `--contact-handle '${opts.contactHandle}' is not the configured peer '${contact}'; ` +
          'this bridge sends only to its configured peer. Change INSTINCT_IMSG_CONTACT or config.json to send elsewhere.',
        8
      );
    }
    const defaultDb = path.join(os.homedir(), 'Library', 'Messages', 'chat.db');
    process.stdout.write(
      JSON.stringify(
        {
          transport: 'imessage',
          imessage_available: process.platform === 'darwin' && fs.existsSync(bridge),
          imessage_bridge: bridge,
          contact,
          contact_source: source,
          config_file: configFile,
          db: opts.db || process.env.IMSG_CHAT_DB || defaultDb,
        },
        null,
        2
      ) + '\n'
    );
    return;
  }

  if (verb === 'probe' || verb === 'read' || verb === 'send') {
    runBridge(bridge, verb, opts, contact);
    return;
  }

  die(`unknown verb '${verb}'; use whoami | probe | read | send`, 2);
}

const IS_MAIN =
  !!process.argv[1] &&
  (() => {
    try {
      return fs.realpathSync(path.resolve(process.argv[1])) === thisModuleRealPath();
    } catch {
      return path.resolve(process.argv[1]) === thisModuleRealPath();
    }
  })();

if (IS_MAIN) {
  main();
}

export { resolveContact, resolveBridgePath, resolveConfigFile, validateTransport, parseCli };
