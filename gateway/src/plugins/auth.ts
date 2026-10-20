/**
 * Supabase JWT verification.
 *
 * Tokens are verified against Supabase's JWKS endpoint (remote key set, cached
 * and auto-rotating). Verification is cryptographic — the gateway never trusts
 * a client-supplied user id. The verified `sub` becomes request.user.id and is
 * what rate limits, quotas, and the backend's ownership checks key on.
 */

import type {
  FastifyInstance,
  FastifyPluginAsync,
  FastifyReply,
  FastifyRequest,
} from 'fastify';
import fp from 'fastify-plugin';
import { createRemoteJWKSet, jwtVerify, type JWTVerifyGetKey } from 'jose';

export interface AuthUser {
  id: string;
  email?: string;
  role?: string;
}

declare module 'fastify' {
  interface FastifyRequest {
    user?: AuthUser;
  }
  interface FastifyInstance {
    /** Populate request.user if a valid token is present. Never rejects. */
    identify: (request: FastifyRequest) => Promise<void>;
    /** Require an authenticated user; replies 401 when absent. */
    authenticate: (request: FastifyRequest, reply: FastifyReply) => Promise<void>;
  }
}

export interface AuthOptions {
  jwksUrl: string;
  /** Pin the token issuer (Supabase: `<project-url>/auth/v1`). Unset = not checked. */
  issuer?: string;
  /** Pin the token audience (Supabase: `authenticated`). Unset = not checked. */
  audience?: string;
  /** Injected in tests so verification runs without a network call. */
  keyResolver?: JWTVerifyGetKey;
  /** DEV ONLY: skip verification entirely, run everything as DEV_USER. */
  devNoAuth?: boolean;
}

function bearerToken(header: string | undefined): string | null {
  if (!header) return null;
  const [scheme, token] = header.split(' ');
  if (!token || scheme?.toLowerCase() !== 'bearer') return null;
  return token.trim() || null;
}

/**
 * Stable so dev data (conversations, quota rows) survives a restart and is not
 * confused with a real Supabase `sub`, which is always a UUID.
 */
export const DEV_USER: AuthUser = {
  id: 'dev-local-user',
  email: 'dev@localhost',
  role: 'authenticated',
};

const authPlugin: FastifyPluginAsync<AuthOptions> = async (app, options) => {
  // Identification runs early (before rate limiting) so limits can key on the
  // verified user id. It never rejects: enforcement is `authenticate`'s job,
  // which keeps unauthenticated traffic inside the IP-keyed rate limit instead
  // of bypassing it with an early 401.
  app.decorate(
    'identify',
    options.devNoAuth ? devIdentify(app) : verifyingIdentify(options),
  );

  // The onRequest hook (app.ts) has already identified every GET and POST, the
  // only methods the proxy accepts, so this only enforces.
  app.decorate('authenticate', async (request: FastifyRequest, reply: FastifyReply) => {
    if (!request.user) {
      await reply
        .code(401)
        .send({ error: 'unauthorized', message: 'a valid bearer token is required' });
    }
  });
};

/** DEV ONLY: every request runs as DEV_USER, so `authenticate` always passes. */
function devIdentify(app: FastifyInstance): (request: FastifyRequest) => Promise<void> {
  // Loud on every boot: the one thing worse than running without auth is not
  // noticing that you are.
  app.log.warn(
    'AUTH DISABLED (GATEWAY_DEV_NO_AUTH) — every request runs as ' +
      `${DEV_USER.id}. Local development only.`,
  );
  return async (request) => {
    request.user = DEV_USER;
  };
}

function verifyingIdentify(options: AuthOptions): (request: FastifyRequest) => Promise<void> {
  if (!options.keyResolver && !options.jwksUrl) {
    // config.ts only *requires* this in production, so outside production the
    // empty string used to reach `new URL` and kill boot with a bare
    // ERR_INVALID_URL that named neither the variable nor the gateway.
    throw new Error(
      'SUPABASE_JWT_JWKS_URL is not set — the gateway cannot verify Supabase tokens',
    );
  }

  const resolveKey: JWTVerifyGetKey =
    options.keyResolver ?? createRemoteJWKSet(new URL(options.jwksUrl));

  // Defence in depth beyond the project-specific signing key: a token signed by
  // the right key but minted for another purpose (wrong issuer or audience) is
  // rejected the same way a bad signature is.
  const verifyOptions = {
    ...(options.issuer ? { issuer: options.issuer } : {}),
    ...(options.audience ? { audience: options.audience } : {}),
  };

  return async (request) => {
    const token = bearerToken(request.headers.authorization);
    if (!token) return;

    try {
      const { payload } = await jwtVerify(token, resolveKey, verifyOptions);
      if (!payload.sub) return;
      request.user = {
        id: payload.sub,
        email: typeof payload.email === 'string' ? payload.email : undefined,
        role: typeof payload.role === 'string' ? payload.role : undefined,
      };
    } catch (error) {
      request.log.warn({ err: (error as Error).message }, 'jwt verification failed');
    }
  };
}

export default fp(authPlugin, { name: 'auth' });
