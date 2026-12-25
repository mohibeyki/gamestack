// @vitest-environment node
import { expect, test } from 'vitest';
import config from '../vite.config';

test('the dev server passes app sign-in and MCP requests to the backend', () => {
  expect(Object.keys(config.server?.proxy ?? {})).toEqual(
    expect.arrayContaining(['/api', '/mcp', '/oauth', '/.well-known']),
  );
});
