// Only the unprivileged script container runs the downloaded module.
import {createInterface} from 'node:readline';
import {pathToFileURL} from 'node:url';

const mod = (await import(pathToFileURL(process.argv[2]))).default;
const spider = typeof mod === 'function' ? new mod() : mod;
const requests = createInterface({input: process.stdin, crlfDelay: Infinity});
for await (const line of requests) {
  try {
    const [method, args] = JSON.parse(line);
    const value = await spider[method](...args);
    process.stdout.write('\nTVBOX_REPLY=' + JSON.stringify(value ?? {}) + '\n');
  } catch {
    process.stdout.write('\nTVBOX_REPLY={}\n');
  }
}
