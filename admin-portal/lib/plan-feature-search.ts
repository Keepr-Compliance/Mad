/**
 * BACKLOG-4299: view-only search over a plan's feature list.
 */

import type { FeatureDefinition } from '@/lib/admin-queries';

type SearchableFeature = Pick<FeatureDefinition, 'key' | 'name' | 'description' | 'category'>;

/** True when the query contains anything other than whitespace. */
export function isFeatureSearchActive(query: string): boolean {
  return query.trim() !== '';
}

/**
 * Features matching the query, in their original order. Every word must appear
 * (case-insensitive) in the feature's name, key, description or category; the
 * words may match different fields. An empty query matches everything.
 */
export function filterFeatures<T extends SearchableFeature>(features: T[], query: string): T[] {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  if (words.length === 0) return features;
  return features.filter((fd) => {
    // The page lists a feature without a category under "general".
    const text = [fd.name, fd.key, fd.description ?? '', fd.category || 'general'].join('\n').toLowerCase();
    return words.every((word) => text.includes(word));
  });
}
