'use client';

/**
 * The signed-in users the page could resolve (pm_list_assignable_users), by id, for
 * naming an internal user. Empty until loaded; a miss renders as "unknown user".
 */

import { createContext, useContext } from 'react';

export type DecisionUserMap = ReadonlyMap<string, { display_name: string | null; email: string }>;

export const DecisionUsersContext = createContext<DecisionUserMap>(new Map());

export function useDecisionUsers(): DecisionUserMap {
  return useContext(DecisionUsersContext);
}
