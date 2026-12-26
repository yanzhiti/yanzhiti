import * as React from "react";
import {
  Card as AppicaCard,
  CardDescription,
  CardFooter,
  CardHeader as AppicaCardHeader,
  CardTitle,
} from "@appica/ui-react/card";

import { cn } from "@lib/utils";

/*
 * Appica 卡片没有 CardContent/CardAction,提供兼容占位避免调用方破坏。
 *
 * 两处与 Appica 默认行为的偏离（都是为了让卡片「看起来是一张规矩的卡片」）：
 *
 * 1. CardHeader 默认带 flex-1 —— 内容少的卡片会把多余高度全部分给标题区，
 *    结果按钮被推到底部、标题下方留一大片空白（系统页「远程控制·安全阀」、
 *    设置概览的多张卡都是这个症状）。本项目卡片的高度都由内容决定，改 flex-none。
 *
 * 2. CardContent 此前是裸 div，没有水平内边距 —— 正文左缘贴着 8px 的卡片内框，
 *    与带 p-6 的标题左缘错开 24px。补上与标题一致的 px-6 / pb-6。
 *    调用方传 className 里的 p-* / px-* / pb-* 仍由 twMerge 覆盖。
 */
function CardHeader({ className, ...props }: React.ComponentProps<typeof AppicaCardHeader>) {
  return <AppicaCardHeader className={cn("flex-none", className)} {...props} />;
}

function CardContent({ className, ...props }: React.ComponentProps<"div">) {
  return <div data-slot="card-content" className={cn("px-6 pb-6", className)} {...props} />;
}

function CardAction({ className, ...props }: React.ComponentProps<"div">) {
  return <div data-slot="card-action" className={className} {...props} />;
}

function Card({ className, ...props }: React.ComponentProps<typeof AppicaCard>) {
  return <AppicaCard data-slot="card" className={className} {...props} />;
}

export { Card, CardHeader, CardFooter, CardTitle, CardAction, CardDescription, CardContent };
