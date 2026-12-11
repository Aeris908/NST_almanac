// Ограничение runtime-модулей чистой копией. Это не файловая/сетевая OS sandbox.
'use strict';

const fs = require('node:fs');
const path = require('node:path');
const {fileURLToPath} = require('node:url');
const {promisify} = require('node:util');
const Module = require('node:module');
const childProcess = require('node:child_process');
const workers = require('node:worker_threads');
const root = fs.realpathSync(process.env.NST_TEST_NODE_ROOT);
const preload = fs.realpathSync(__filename);
const nodeOptions = '--no-global-search-paths --require ' + JSON.stringify(preload);

if (typeof Module.registerHooks !== 'function') {
  throw new Error('Для ограничения Node-модулей нужен Node с module.registerHooks');
}

function unavailable(specifier) {
  const error = new Error('Node-модуль вне чистой копии: ' + specifier);
  error.code = 'MODULE_NOT_FOUND';
  return error;
}

function check(url) {
  if (url.startsWith('node:')) return;
  if (!url.startsWith('file:')) throw unavailable(url);
  const filename = fs.realpathSync(fileURLToPath(url));
  const relative = path.relative(root, filename);
  if (relative === '..' || relative.startsWith('..' + path.sep) || path.isAbsolute(relative)) {
    throw unavailable(url);
  }
}

Module.registerHooks({
  resolve(specifier, context, nextResolve) {
    const result = nextResolve(specifier, context);
    check(result.url);
    return result;
  },
  load(url, context, nextLoad) {
    check(url);
    return nextLoad(url, context);
  },
});

function environment(supplied) {
  // SHARE_ENV — специальный sentinel, а не обычный объект для копирования.
  if (supplied === workers.SHARE_ENV) return supplied;
  const result = {...(supplied || process.env)};
  for (const key of Object.keys(result)) {
    if (['NODE_PATH', 'NODE_OPTIONS', 'NST_TEST_NODE_ROOT'].includes(key.toUpperCase())) delete result[key];
  }
  result.NODE_OPTIONS = nodeOptions;
  result.NST_TEST_NODE_ROOT = root;
  return result;
}

function guardedArgs(name, args) {
  const index = name === 'exec' || name === 'execSync' ? 1
    : Array.isArray(args[1]) || (name === 'fork' && args[1] === undefined) ? 2 : 1;
  const supplied = args[index];
  const options = supplied && typeof supplied === 'object' ? supplied : {};
  const guarded = {...options, env:environment(options.env)};
  if (typeof supplied === 'function') args.splice(index, 0, guarded);
  else args[index] = guarded;
  return args;
}

function wrapChildProcess(name, original) {
  const guarded = function(...args) {
    return Reflect.apply(original, this, guardedArgs(name, args));
  };
  // Штатный custom promisifier сохраняет {stdout, stderr}, ошибки и promise.child.
  // Его аргументы тоже обрабатываются guard, иначе options.env обойдёт preload.
  const custom = original[promisify.custom];
  if (typeof custom === 'function') {
    Object.defineProperty(guarded, promisify.custom, {
      configurable:true,
      value:function(...args) {
        return Reflect.apply(custom, this, guardedArgs(name, args));
      },
    });
  }
  return guarded;
}

// env:{} и execArgv:[] у обычных дочерних вызовов также сохраняют наш preload.
process.env.NODE_OPTIONS = nodeOptions;
delete process.env.NODE_PATH;
for (const name of ['spawn', 'spawnSync', 'execFile', 'execFileSync', 'fork', 'exec', 'execSync']) {
  const original = childProcess[name];
  childProcess[name] = wrapChildProcess(name, original);
}

const Worker = workers.Worker;
workers.Worker = class extends Worker {
  constructor(filename, options = {}) {
    const execArgv = options.execArgv === undefined ? process.execArgv : options.execArgv;
    super(filename, {...options, env:environment(options.env),
      execArgv:['--require', preload, ...execArgv]});
  }
};
Module.syncBuiltinESMExports();
