import { formatINR } from './formatters';

const VARIANT_SUFFIX_RE = /\s*\((Regular|Large|Combo|Special)\)\s*$/i;

export function normalizeBaseDishName(name) {
  const cleaned = String(name || '').trim().replace(/\s+/g, ' ');
  return cleaned.replace(VARIANT_SUFFIX_RE, '').trim();
}

export function extractVariantSuffix(name) {
  const cleaned = String(name || '').trim().replace(/\s+/g, ' ');
  const match = cleaned.match(VARIANT_SUFFIX_RE);
  return match ? match[1].charAt(0).toUpperCase() + match[1].slice(1).toLowerCase() : null;
}

function buildEquivalenceSignature(item) {
  const allergens = Array.isArray(item.allergens)
    ? item.allergens.map((a) => String(a || '').trim().toLowerCase()).sort().join(',')
    : '';
  return [
    String(item.name || '').trim(),
    Number(item.price).toFixed(2),
    String(item.veg_type || ''),
    Boolean(item.jain_friendly),
    Boolean(item.is_available),
    allergens,
    item.prep_minutes ?? '',
    String(item.description || '').trim(),
    String(item.category || '').trim(),
  ].join('|');
}

/**
 * Group restaurant menu items by normalized base dish name while preserving
 * each option's real DB menu item ID, price, availability, and safety metadata.
 * Exact equivalent rows are consolidated cleanly for presentation only.
 */
export function groupMenuItemsByFamily(items) {
  if (!Array.isArray(items) || items.length === 0) return [];

  const groupsMap = new Map();
  for (const item of items) {
    const baseName = normalizeBaseDishName(item.name) || String(item.name || 'Dish');
    const key = baseName.toLowerCase();
    let group = groupsMap.get(key);
    if (!group) {
      group = {
        key,
        baseName,
        rawVariants: [],
        seenSignatures: new Set(),
      };
      groupsMap.set(key, group);
    }

    const sig = buildEquivalenceSignature(item);
    if (group.seenSignatures.has(sig)) {
      continue;
    }
    group.seenSignatures.add(sig);
    group.rawVariants.push(item);
  }

  const result = [];
  for (const group of groupsMap.values()) {
    const countsBySuffixAndPrice = new Map();
    for (const v of group.rawVariants) {
      const suffix = extractVariantSuffix(v.name) || '';
      const spKey = `${suffix}|${Number(v.price).toFixed(2)}`;
      countsBySuffixAndPrice.set(spKey, (countsBySuffixAndPrice.get(spKey) || 0) + 1);
    }

    const variants = group.rawVariants.map((v) => {
      const suffix = extractVariantSuffix(v.name);
      const spKey = `${suffix || ''}|${Number(v.price).toFixed(2)}`;
      const needsDisambiguation = (countsBySuffixAndPrice.get(spKey) || 0) > 1;
      const baseLabel = suffix ? `${suffix} · ${formatINR(v.price)}` : formatINR(v.price);
      const extraPrep = needsDisambiguation && v.prep_minutes != null ? ` (${v.prep_minutes}m)` : '';
      return {
        ...v,
        variantSuffix: suffix,
        optionLabel: `${baseLabel}${extraPrep}`,
      };
    });

    result.push({
      key: `${group.key}-${variants[0]?.id ?? '0'}`,
      baseName: group.baseName,
      variants,
    });
  }

  return result;
}
