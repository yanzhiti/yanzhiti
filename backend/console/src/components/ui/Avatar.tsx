import React from "react";
import styles from "./ui.module.less";

export interface AvatarProps {
  size?: number | "small" | "default" | "large";
  shape?: "circle" | "square";
  icon?: React.ReactNode;
  src?: string;
  alt?: string;
  children?: React.ReactNode;
  style?: React.CSSProperties;
  className?: string;
  onClick?: React.MouseEventHandler;
}

const sizeMap: Record<string, number> = {
  small: 24,
  default: 32,
  large: 40,
};

export const Avatar: React.FC<AvatarProps> = ({
  size = "default",
  shape = "circle",
  icon,
  src,
  alt,
  children,
  style,
  className,
  onClick,
}) => {
  const px = typeof size === "number" ? size : sizeMap[size];
  const cls = [
    styles.avatar,
    shape === "square" ? styles.avatarSquare : styles.avatarCircle,
    className ?? "",
  ].join(" ");
  const cssStyle: React.CSSProperties = {
    width: px,
    height: px,
    fontSize: px / 2,
    lineHeight: `${px}px`,
    ...style,
  };
  return (
    <span className={cls} style={cssStyle} onClick={onClick}>
      {src ? (
        <img src={src} alt={alt} className={styles.avatarImg} />
      ) : (
        icon ?? children
      )}
    </span>
  );
};
