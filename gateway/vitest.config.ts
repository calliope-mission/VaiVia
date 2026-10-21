import { defineConfig } from 'vitest/config';

export default defineConfig({
  test: {
    // The first buildApp in each file loads Fastify and its plugins: ~0.8 s on
    // an idle machine, past the 5 s default when the full infra/check.sh run
    // has the machine busy. These tests pin behaviour, not speed.
    testTimeout: 20_000,
    hookTimeout: 20_000,
  },
});
