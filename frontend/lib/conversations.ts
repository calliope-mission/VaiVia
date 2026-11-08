/**
 * Conversation history, read straight from Supabase with the anon key.
 *
 * This is not a hole in the "gateway is the only network surface" rule: the
 * rule guards the backend, Neo4j, and OpenAI. Supabase is already a public
 * surface the browser talks to for auth, and the migration's row-level
 * security policies (select-only, `auth.uid() = user_id`) exist precisely so
 * clients can read their own history without a round-trip through the stack.
 * Writes still happen only in the backend via the service role.
 */

import { fetchRoutesByIds } from './api';
import { getSupabase } from './supabaseClient';
import type { ChatMessage, Loop } from './types';

export interface ConversationSummary {
  id: string;
  title: string;
  updated_at: string;
}

interface MessageRow {
  id?: string;
  role: string;
  content: string;
  result_refs?: { loop_ids?: string[]; catalogue_results?: Partial<import('./types').ChatResults>; catalogue_cards?: { id: string; version: number; character?: string; geometry_character?: string; match_status: 'match' | 'alternative'; differences?: string[] }[] } | null;
}

/** Rows from the messages table -> the ChatPanel's message shape.
 *
 * System turns are dropped: they are prompt plumbing, not conversation. Rows
 * arrive in created_at order and stay in that order.
 *
 * An assistant row's stored loop ids are rehydrated into cards through
 * `byId` (fetched once for the whole conversation): the transcript reads
 * back with the same cards the live answer had, in the same order. An id
 * whose route left the catalogue is simply absent from `byId` and drops out
 * of that turn's cards — never the whole turn. Trail ids are not rehydrated
 * (no by-ids template for trails); the prose still resumes.
 */
export function toChatMessages(
  rows: MessageRow[],
  byId: Map<string, Loop> = new Map(),
): ChatMessage[] {
  return rows
    .filter((row): row is MessageRow & { role: 'user' | 'assistant' } =>
      row.role === 'user' || row.role === 'assistant',
    )
    .map((row) => {
      const loops = (row.result_refs?.loop_ids ?? [])
        .map((id) => byId.get(id))
        .filter((loop): loop is Loop => Boolean(loop));
      const savedCatalogue = row.result_refs?.catalogue_cards;
      const approvedVersions = savedCatalogue?.flatMap((saved) => {
        const current = (saved.geometry_character && byId.get(`${saved.id}:${saved.geometry_character}`)) || byId.get(saved.id);
        return current && current.version === saved.version && (!saved.character || current.character === saved.character) ? [{ ...current, ...saved }] : [];
      });
      return {
        role: row.role,
        content: row.content,
        // Only assistant turns take feedback; a user turn needs no handle.
        ...(row.role === 'assistant' && row.id && { messageId: row.id }),
        ...(savedCatalogue ? {
          results: {
            kind: 'loop_search' as const,
            ...row.result_refs?.catalogue_results,
            loops: approvedVersions?.filter((r) => r.match_status === 'match') ?? [],
            alternatives: approvedVersions?.filter((r) => r.match_status === 'alternative') ?? [],
            unavailable_route_ids: savedCatalogue.filter((r) => !approvedVersions?.some((v) => v.id === r.id)).map((r) => r.id),
          },
        } : loops.length > 0 && {
          results: { kind: 'loop_search' as const, loops },
        }),
      };
    });
}

/** A stored title, or a stable fallback so untitled rows are still clickable. */
export function conversationTitle(
  row: { title: string | null; created_at: string },
): string {
  if (row.title?.trim()) return row.title;
  const day = row.created_at.slice(0, 10);
  return `Conversation from ${day}`;
}

export async function listConversations(): Promise<ConversationSummary[]> {
  const { data, error } = await getSupabase()
    .from('conversations')
    .select('id, title, created_at, updated_at')
    // Newest CONVERSATION first. created_at, not updated_at: add_message
    // never bumps updated_at, so ordering on it is ordering on creation
    // anyway — spelled honestly here.
    .order('created_at', { ascending: false })
    .limit(50);
  if (error) throw new Error(error.message);
  return (data ?? []).map((row) => ({
    id: row.id as string,
    title: conversationTitle(row as { title: string | null; created_at: string }),
    updated_at: row.updated_at as string,
  }));
}

export async function loadMessages(conversationId: string): Promise<ChatMessage[]> {
  const { data, error } = await getSupabase()
    .from('messages')
    .select('id, role, content, result_refs, created_at')
    .eq('conversation_id', conversationId)
    .order('created_at', { ascending: true })
    .limit(200);
  if (error) throw new Error(error.message);
  const rows = (data ?? []) as MessageRow[];
  // One call per character view across the conversation, preserving exact
  // activity/leg metrics when an itinerary supports several characters.
  const groups = new Map<string, Set<string>>();
  for (const row of rows) {
    const saved = row.result_refs?.catalogue_cards;
    if (saved) for (const ref of saved) {
      const key = ref.geometry_character ?? '';
      if (!groups.has(key)) groups.set(key, new Set());
      groups.get(key)!.add(ref.id);
    }
    else for (const id of row.result_refs?.loop_ids ?? []) {
      if (!groups.has('')) groups.set('', new Set());
      groups.get('')!.add(id);
    }
  }
  const byId = new Map<string, Loop>();
  await Promise.all([...groups].map(async ([character, ids]) => {
    const hydrated = await (character ? fetchRoutesByIds([...ids], character) : fetchRoutesByIds([...ids])).catch(() => null);
    for (const loop of hydrated?.routes ?? []) {
      byId.set(loop.geometry_character ? `${loop.id}:${loop.geometry_character}` : loop.id, loop);
      if (!byId.has(loop.id)) byId.set(loop.id, loop);
    }
  }));
  return toChatMessages(rows, byId);
}
