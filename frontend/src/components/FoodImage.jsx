import React, { useState } from 'react';
import { GenieLogoIcon } from './Icons';

export function isSafeImageSrc(src) {
  if (typeof src !== 'string') return false;
  const trimmed = src.trim();
  if (!trimmed) return false;
  // Allow app-relative static paths like /images/... (reject protocol-relative //...)
  if (/^\/(?!\/)[^\s"'<>]+$/.test(trimmed)) {
    return true;
  }
  try {
    const parsed = new URL(trimmed);
    return parsed.protocol === 'https:' || parsed.protocol === 'http:';
  } catch {
    return false;
  }
}

/**
 * Lazy-loaded restaurant or dish image with graceful warm placeholder fallback.
 * Never displays broken-image icons when image_url is missing, invalid, or fails to load.
 */
export function FoodImage({
  src,
  alt = '',
  className = '',
  variant = 'dish',
  showFallbackLabel = false,
  style,
}) {
  const [failedSrc, setFailedSrc] = useState(null);
  const safeSrc = isSafeImageSrc(src) ? src.trim() : null;
  const showImage = Boolean(safeSrc) && failedSrc !== safeSrc;

  if (!showImage) {
    return (
      <div
        className={`food-image-fallback ${variant} ${className}`.trim()}
        style={style}
        role="img"
        aria-label={alt || (variant === 'restaurant' ? 'Restaurant image placeholder' : 'Dish image placeholder')}
      >
        <GenieLogoIcon size={variant === 'restaurant' ? 32 : 24} />
        {showFallbackLabel && alt && (
          <span className="food-image-fallback-label">{alt}</span>
        )}
      </div>
    );
  }

  return (
    <img
      src={safeSrc}
      alt={alt}
      loading="lazy"
      decoding="async"
      className={`food-image ${variant} ${className}`.trim()}
      style={style}
      onError={() => setFailedSrc(safeSrc)}
    />
  );
}
