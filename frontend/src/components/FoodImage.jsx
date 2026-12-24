import React, { useState } from 'react';
import { GenieLogoIcon } from './Icons';

/**
 * Lazy-loaded restaurant or dish image with graceful warm placeholder fallback.
 * Never displays broken-image icons when image_url is missing or fails to load.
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
  const showImage = Boolean(src) && failedSrc !== src;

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
      src={src}
      alt={alt}
      loading="lazy"
      decoding="async"
      className={`food-image ${variant} ${className}`.trim()}
      style={style}
      onError={() => setFailedSrc(src)}
    />
  );
}
