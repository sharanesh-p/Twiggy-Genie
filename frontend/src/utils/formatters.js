export function formatINR(amount) {
  const num = Number(amount || 0);
  return `₹${num.toFixed(num % 1 === 0 ? 0 : 2)}`;
}

export function formatDateTime(isoString) {
  if (!isoString) return '';
  const date = new Date(isoString);
  if (Number.isNaN(date.getTime())) return isoString;
  return date.toLocaleString('en-IN', {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

export function formatOrderStatus(status) {
  const map = {
    PLACED: { label: 'Placed', tone: 'info' },
    CONFIRMED: { label: 'Confirmed', tone: 'info' },
    PREPARING: { label: 'Preparing', tone: 'warning' },
    OUT_FOR_DELIVERY: { label: 'Out for Delivery', tone: 'warning' },
    DELIVERED: { label: 'Delivered', tone: 'success' },
    CANCELLED: { label: 'Cancelled', tone: 'danger' },
  };
  return map[status] || { label: status || 'Unknown', tone: 'neutral' };
}

const CUISINE_THEMES = {
  'North Indian': { bg: '#FFF1E6', accent: '#C2410C', tag: 'Tandoor & Curries' },
  'South Indian': { bg: '#ECFDF5', accent: '#047857', tag: 'Dosas & Filter Coffee' },
  'Pan-Asian': { bg: '#FEF2F2', accent: '#B91C1C', tag: 'Wok & Dim Sum' },
  Italian: { bg: '#FEFCE8', accent: '#A16207', tag: 'Wood-Fired & Pasta' },
  'Healthy & Salads': { bg: '#F0FDF4', accent: '#15803D', tag: 'Bowls & Cold-Pressed' },
  Hyderabadi: { bg: '#FDF4FF', accent: '#7E22CE', tag: 'Dum Biryani & Kebabs' },
};

export function getCuisineTheme(cuisine) {
  return (
    CUISINE_THEMES[cuisine] || {
      bg: '#FFF7ED',
      accent: '#EA580C',
      tag: cuisine || 'Kitchen',
    }
  );
}
