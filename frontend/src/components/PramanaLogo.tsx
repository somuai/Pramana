import React from "react";

interface PramanaLogoProps {
  size?: number;
  className?: string;
  monochrome?: boolean;
  label?: string;
}

/**
 * Pramana "Triad Aperture" symbol.
 * Automatically selects the wide-channel optical cut at <= 24px
 * so browser-tab and compact-rail renderings stay sharp.
 */
export const PramanaLogo: React.FC<PramanaLogoProps> = ({
  size = 24,
  className,
  monochrome = false,
  label = "Pramana",
}) => {
  const bladeColor = monochrome ? "currentColor" : "#18181B";
  const coreColor = monochrome ? "currentColor" : "#1D4ED8";
  const useSmallCut = size <= 24;

  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      viewBox="0 0 256 256"
      width={size}
      height={size}
      role="img"
      aria-label={label}
      className={className}
    >
      {useSmallCut ? (
        <g>
          <path
            fill={bladeColor}
            d="M92.91 78.00 L70.97 40.00 L209.56 40.00 A110 110 0 0 1 231.01 78.00 Z"
          />
          <path
            fill={bladeColor}
            d="M172.59 100.00 L216.47 100.00 L147.17 220.02 A110 110 0 0 1 103.54 219.60 Z"
          />
          <path
            fill={bladeColor}
            d="M113.70 158.00 L91.76 196.00 L22.46 75.98 A110 110 0 0 1 44.65 38.40 Z"
          />
          <circle cx="126.4" cy="112.0" r="18" fill={coreColor} />
        </g>
      ) : (
        <g>
          <path
            fill={bladeColor}
            d="M96.78 85.50 L73.68 45.50 L205.49 45.50 A104 104 0 0 1 226.96 85.50 Z"
          />
          <path
            fill={bladeColor}
            d="M166.06 101.50 L212.25 101.50 L146.35 215.65 A104 104 0 0 1 100.97 214.24 Z"
          />
          <path
            fill={bladeColor}
            d="M117.56 153.50 L94.47 193.50 L28.57 79.35 A104 104 0 0 1 52.47 40.76 Z"
          />
          <circle cx="126.8" cy="113.5" r="16" fill={coreColor} />
        </g>
      )}
    </svg>
  );
};
