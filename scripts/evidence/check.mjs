// Source-owner entry point. The workspace never invokes this hook from evidence.
import {spawnSync} from 'node:child_process';
import {randomUUID} from 'node:crypto';
import {readFileSync, realpathSync} from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';

const root = realpathSync(fileURLToPath(new URL('../../', import.meta.url)));

function installedPath(value) {
  if (typeof value !== 'string' || !path.isAbsolute(value)) {
    throw new Error('Expected an absolute installation path');
  }
  const relative = path.relative(root, realpathSync(value));
  if (relative !== '..' && !relative.startsWith('..' + path.sep)) {
    throw new Error('Keep the installation outside the producer checkout');
  }
  return value;
}

function run(executable, args) {
  const child = spawnSync(executable, args, {cwd: root, stdio: 'inherit'});
  if (child.error) throw child.error;
  return child.status ?? 1;
}

function npm(...args) {
  return run(process.execPath, [process.env.npm_execpath, ...args]);
}

function check() {
  const configPath = process.env.LOGGIFY_ALIGN_INSTALLATION;
  if (configPath === undefined) return npm('run', 'build') || npm('test');
  const config = JSON.parse(readFileSync(installedPath(configPath), 'utf8'));
  const required = ['align', 'case', 'db', 'output_root', 'policy', 'python', 'source', 'sources'];
  if (Object.keys(config).sort().join() !== required.join()) throw new Error('Invalid release installation');
  const output = path.join(installedPath(config.output_root), randomUUID());
  console.log('Gateway release capture:', output);
  const gateway = run(installedPath(config.python), ['-B',
    path.join(installedPath(config.align), 'tools/sandbox_workspace/native_intake.py'),
    'capture', '--release-checkout', '--checkout', root, '--policy', installedPath(config.policy),
    '--db', installedPath(config.db), '--case', config.case, '--source', config.source,
    '--sources', installedPath(config.sources), '--output', output]);
  if (gateway) return gateway;
  // Keep ordinary workspace build products and run the independent SDK checks.
  return npm('run', 'build') || npm('test', '--workspace', '@loggify/sdk');
}

try {
  process.exitCode = check();
} catch (error) {
  console.error(error.message);
  process.exitCode = 1;
}
