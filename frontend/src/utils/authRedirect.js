export const EMAIL_PATTERN = /^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$/;

export const OFFICIAL_ALLERGEN_OPTIONS = [
  { id: 'dairy', label: 'Dairy' },
  { id: 'egg', label: 'Egg' },
  { id: 'gluten', label: 'Gluten' },
  { id: 'peanut', label: 'Peanut' },
  { id: 'shellfish', label: 'Shellfish' },
  { id: 'soy', label: 'Soy' },
  { id: 'tree_nut', label: 'Tree Nut' },
];

export const DIET_OPTIONS = [
  { id: 'veg', label: 'Vegetarian', subtitle: 'Pure plant-based & dairy dishes (no egg/meat)' },
  { id: 'nonveg', label: 'Non-Vegetarian', subtitle: 'Includes chicken, seafood, mutton & more' },
  { id: 'eggetarian', label: 'Eggetarian', subtitle: 'Vegetarian & egg dishes (no meat/seafood)' },
  { id: 'jain', label: 'Jain', subtitle: 'Strict Jain-friendly vegetarian dishes only' },
];

export const OFFICIAL_CITIES = [
  'Bengaluru',
  'Chennai',
  'Delhi',
  'Hyderabad',
  'Mumbai',
  'Pune',
];

function escapeRegex(value) {
  return value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

export function findOfficialCity(city) {
  const cleaned = String(city || '').trim().replace(/\s+/g, ' ').toLowerCase();
  if (!cleaned) return null;
  for (const official of OFFICIAL_CITIES) {
    if (cleaned === official.toLowerCase()) {
      return official;
    }
  }
  return null;
}

/**
 * Validate consistency between selected city and delivery address.
 * Rejects when an official city is selected and the address explicitly names a different official city.
 * Permits street/locality-only addresses and custom cities without unsupported claims.
 */
export function validateCityAddressConsistency(city, deliveryAddress) {
  const canonicalCity = findOfficialCity(city);
  if (!canonicalCity) return null;

  const cleanedAddr = String(deliveryAddress || '').trim().replace(/\s+/g, ' ');
  if (!cleanedAddr) return null;

  for (const official of OFFICIAL_CITIES) {
    if (official === canonicalCity) continue;
    const pattern = new RegExp(`(?<![A-Za-z0-9])${escapeRegex(official)}(?![A-Za-z0-9])`, 'i');
    if (pattern.test(cleanedAddr)) {
      return `The delivery address mentions ${official}, but your selected city is ${canonicalCity}. Please correct one of these fields.`;
    }
  }
  return null;
}

export const EGG_ALLERGY_DIET_DISABLED_MSG =
  'Eggetarian includes eggs and is incompatible with your declared egg allergy. Choose another dietary preference.';

export const EGG_ALLERGY_CHIP_BLOCKED_MSG =
  'Your current diet preference includes eggs. To declare an egg allergy, change your dietary preference from Eggetarian first.';

export const EGG_ALLERGY_EXISTING_CONFLICT_MSG =
  'Your saved profile has both Eggetarian diet and an Egg allergy. Resolve this conflict by changing your dietary preference or removing Egg from allergens before saving.';

export function hasEggAllergy(allergens) {
  if (!Array.isArray(allergens)) return false;
  return allergens.some((item) => String(item || '').trim().toLowerCase() === 'egg');
}

export function hasEggDietAllergyConflict(diet, allergens) {
  const normalizedDiet = String(diet || '').trim().toLowerCase();
  return normalizedDiet === 'eggetarian' && hasEggAllergy(allergens);
}

const AUTH_ROUTES = new Set([
  '/',
  '/login',
  '/signup',
  '/onboarding',
  '/onboarding/personal',
  '/onboarding/preferences',
  '/onboarding/location',
]);

export function parseAllergensInput(raw) {
  const seen = new Set();
  const normalized = [];
  for (const part of String(raw || '').split(',')) {
    const cleaned = part.trim().toLowerCase();
    if (cleaned && !seen.has(cleaned)) {
      seen.add(cleaned);
      normalized.push(cleaned);
    }
  }
  return normalized;
}

export function getOnboardingPathForUser(user) {
  if (!user || user.onboarding_completed) {
    return '/restaurants';
  }
  const step = Number(user.onboarding_step || 1);
  if (step <= 1) return '/onboarding/personal';
  if (step === 2) return '/onboarding/preferences';
  return '/onboarding/location';
}

/**
 * Resolve a post-authentication redirect target safely.
 * Rejects external URLs, protocol-relative URLs (//...), backslash variants,
 * and authentication/onboarding routes to prevent open redirects and loops.
 */
export function resolveAuthRedirectTarget(locationState, fallback = '/restaurants') {
  const from = locationState?.from;
  if (!from) return fallback;

  let rawTarget = '';
  if (typeof from === 'string') {
    rawTarget = from.trim();
  } else if (typeof from === 'object' && from !== null && typeof from.pathname === 'string') {
    const pathname = from.pathname.trim();
    const search = typeof from.search === 'string' ? from.search : '';
    const hash = typeof from.hash === 'string' ? from.hash : '';
    rawTarget = `${pathname}${search}${hash}`;
  }

  if (
    !rawTarget ||
    !rawTarget.startsWith('/') ||
    rawTarget.startsWith('//') ||
    rawTarget.includes('\\')
  ) {
    return fallback;
  }

  const pathnameOnly = rawTarget.split(/[?#]/, 1)[0];
  if (AUTH_ROUTES.has(pathnameOnly)) {
    return fallback;
  }

  return rawTarget;
}

export function buildSafeFromState(locationState) {
  const from = locationState?.from;
  if (!from) return undefined;
  const resolved = resolveAuthRedirectTarget(locationState, '');
  return resolved ? { from: resolved } : undefined;
}
