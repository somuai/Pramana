import * as React from "react";
import {
  createLibrary,
  defineAction,
  defineComponent,
  type ComponentGroup,
  type PromptOptions,
  useTriggerAction,
} from "@openuidev/react-lang";
import {
  CardHeader as OpenUICardHeader,
  ListBlock as OpenUIListBlock,
  ListItem as OpenUIListItem,
} from "@openuidev/react-ui";
import {
  openuiChatLibrary,
  openuiLibrary,
} from "@openuidev/react-ui/genui-lib";
import { ChevronRight } from "lucide-react";
import { z } from "zod/v4";
import { AbstentionCalloutComponent } from "./AbstentionCallout";
import { useCitationContext } from "./citationContext";
import {
  renderInlineCitationsAsNodes,
  transformInlineCitationsToLinks,
} from "./citationEnhancer";

const {
  Stack,
  Card,
  Table,
  Col,
  BarChart: BarChartComp,
  LineChart: LineChartComp,
  Series,
  Tabs,
  TabItem,
  Accordion,
  AccordionItem,
  Button,
  Buttons,
  ListItem,
  SnippetCardBlock,
  SnippetCardItem,
  Text,
  BoldText,
  IconText,
  Icon,
} = openuiLibrary.components;

const { FollowUpBlock, FollowUpItem } = openuiChatLibrary.components;

const BaseMarkDownRenderer = openuiLibrary.components.MarkDownRenderer;
const BaseTextContent = openuiLibrary.components.TextContent;
const BaseCallout = openuiLibrary.components.Callout;
const BaseCardHeader = openuiLibrary.components.CardHeader;
const BaseListBlock = openuiLibrary.components.ListBlock;

/**
 * Custom OpenUI action allowing interactive buttons or source affordances inside
 * generated dashboards to highlight the exact chunk in the Evidence Inspector.
 */
export const OpenSource = defineAction({
  name: "OpenSource",
  params: z.object({
    docName: z.string(),
    page: z.number(),
  }),
  description:
    "Open and highlight the cited document and page in the Evidence Inspector",
});

/**
 * Standalone warm amber refusal card emitted cleanly when retrieval confidence
 * is below ABSTENTION_THRESHOLD or Stage-2 grounding detects INSUFFICIENT_EVIDENCE.
 */
export const AbstentionCallout = defineComponent({
  name: "AbstentionCallout",
  props: z.object({
    title: z.string(),
    reason: z.string(),
    closestDocs: z.array(z.string()),
  }),
  description:
    "Standalone warm amber refusal card used strictly when evidence is insufficient.",
  component: AbstentionCalloutComponent,
});

const PramanaMarkDownRenderer = defineComponent({
  name: "MarkDownRenderer",
  props: BaseMarkDownRenderer.props,
  description: BaseMarkDownRenderer.description,
  component: (renderProps) => {
    const { citations } = useCitationContext();
    const raw =
      renderProps.props?.textMarkdown == null
        ? ""
        : String(renderProps.props.textMarkdown);
    const enriched = transformInlineCitationsToLinks(raw, citations);
    const BaseComp = BaseMarkDownRenderer.component;
    return React.createElement(BaseComp, {
      ...renderProps,
      props: { ...renderProps.props, textMarkdown: enriched },
    });
  },
});

const PramanaTextContent = defineComponent({
  name: "TextContent",
  props: BaseTextContent.props,
  description: BaseTextContent.description,
  component: (renderProps) => {
    const { citations } = useCitationContext();
    const raw =
      renderProps.props?.text == null ? "" : String(renderProps.props.text);
    const enriched = transformInlineCitationsToLinks(raw, citations);
    const BaseComp = BaseTextContent.component;
    return React.createElement(BaseComp, {
      ...renderProps,
      props: { ...renderProps.props, text: enriched },
    });
  },
});

const PramanaCallout = defineComponent({
  name: "Callout",
  props: BaseCallout.props,
  description: BaseCallout.description,
  component: (renderProps) => {
    const { citations, onCitationClick } = useCitationContext();
    const rawDesc =
      renderProps.props?.description == null
        ? ""
        : String(renderProps.props.description);
    const enrichedNodes = renderInlineCitationsAsNodes(
      rawDesc,
      citations,
      onCitationClick,
    );
    const BaseComp = BaseCallout.component;
    return React.createElement(BaseComp, {
      ...renderProps,
      props: { ...renderProps.props, description: enrichedNodes },
    });
  },
});

const PramanaCardHeader = defineComponent({
  name: "CardHeader",
  props: BaseCardHeader.props,
  description: BaseCardHeader.description,
  component: ({ props }) => {
    const { citations, onCitationClick } = useCitationContext();
    const rawSub = props?.subtitle == null ? undefined : String(props.subtitle);
    const enrichedSub = rawSub
      ? renderInlineCitationsAsNodes(rawSub, citations, onCitationClick)
      : undefined;
    return React.createElement(OpenUICardHeader, {
      title: props?.title,
      subtitle: enrichedSub,
    });
  },
});

const PramanaListBlock = defineComponent({
  name: "ListBlock",
  props: BaseListBlock.props,
  description: BaseListBlock.description,
  component: ({ props }) => {
    const triggerAction = useTriggerAction();
    const { citations, onCitationClick } = useCitationContext();
    const items = (props?.items ?? []) as Array<{
      props?: {
        title?: unknown;
        subtitle?: unknown;
        image?: { src?: string; alt: string };
        actionLabel?: unknown;
        action?: unknown;
      };
    }>;
    const variant = (props?.variant ?? "number") as "number" | "image";
    const size = (props?.size ?? "default") as "default" | "small";
    const listHasSubtitle = items.some((item) => Boolean(item?.props?.subtitle));

    const itemElements = items.map((item, index) => {
      const title = String(item?.props?.title ?? "");
      const rawSubtitle =
        item?.props?.subtitle == null ? undefined : String(item.props.subtitle);
      const subtitle = rawSubtitle
        ? renderInlineCitationsAsNodes(rawSubtitle, citations, onCitationClick)
        : undefined;
      const actionLabel =
        item?.props?.actionLabel == null
          ? undefined
          : String(item.props.actionLabel);
      const action = item?.props?.action;
      const hasAction = Boolean(action);
      const handleClick = hasAction
        ? () => triggerAction(title, undefined, action as never)
        : undefined;
      return React.createElement(OpenUIListItem, {
        key: index,
        title,
        subtitle,
        listHasSubtitle,
        image: variant === "image" ? item?.props?.image : undefined,
        actionLabel: hasAction ? actionLabel : undefined,
        actionIcon: hasAction
          ? React.createElement(ChevronRight, { size: 16 })
          : undefined,
        onClick: handleClick,
      });
    });

    return React.createElement(OpenUIListBlock, {
      variant,
      size,
      children: itemElements,
    });
  },
});

const PRAMANA_COMPONENT_GROUPS: ComponentGroup[] = [
  {
    name: "Layout & Disclosure",
    components: ["Stack", "Card", "Tabs", "TabItem", "Accordion", "AccordionItem"],
  },
  {
    name: "Content, Tables & Charts",
    components: [
      "CardHeader",
      "MarkDownRenderer",
      "TextContent",
      "Callout",
      "Table",
      "Col",
      "BarChart",
      "LineChart",
      "Series",
      "AbstentionCallout",
    ],
  },
  {
    name: "KPI Cards, Lists & Actions",
    components: [
      "SnippetCardBlock",
      "SnippetCardItem",
      "IconText",
      "BoldText",
      "Text",
      "Icon",
      "ListBlock",
      "ListItem",
      "Button",
      "Buttons",
      "FollowUpBlock",
      "FollowUpItem",
    ],
  },
];

export const library = createLibrary({
  root: "Stack",
  componentGroups: PRAMANA_COMPONENT_GROUPS,
  components: [
    Stack,
    Card,
    PramanaCardHeader,
    PramanaMarkDownRenderer,
    PramanaTextContent,
    PramanaCallout,
    Table,
    Col,
    BarChartComp,
    LineChartComp,
    Series,
    Tabs,
    TabItem,
    Accordion,
    AccordionItem,
    PramanaListBlock,
    ListItem,
    Button,
    Buttons,
    SnippetCardBlock,
    SnippetCardItem,
    Text,
    BoldText,
    IconText,
    Icon,
    FollowUpBlock,
    FollowUpItem,
    AbstentionCallout,
  ],
  actions: [OpenSource],
});

export const pramanaLibrary = library;

export const pramanaPromptOptions: PromptOptions = {
  bindings: false,
  examples: [
    `Example 1 — Grounded SLA & Chart Dashboard:
root = Stack([header, summary, kpis, chart, followUps])
header = CardHeader("API Rate Limits & Uptime SLAs", "Verified tier thresholds [06_api_rate_limits_sla_tiers.txt, p. 1]")
summary = MarkDownRenderer("Starter guarantees **120 req/min**, Growth **600 req/min**, and Enterprise **3,000 req/min** [06_api_rate_limits_sla_tiers.txt, p. 1].")
kpis = SnippetCardBlock([k1, k2, k3])
k1 = SnippetCardItem("s", IconText(Icon("gauge", "arrows"), "neutral", "m", "Starter", "Default", false, "horizontal"), BoldText("number", "120 req/min", "99.5% SLA", "metric"))
k2 = SnippetCardItem("g", IconText(Icon("zap", "general"), "neutral", "m", "Growth", "Production", false, "horizontal"), BoldText("number", "600 req/min", "99.9% SLA", "metric"))
k3 = SnippetCardItem("e", IconText(Icon("shield-check", "security"), "neutral", "m", "Enterprise", "Dedicated", false, "horizontal"), BoldText("number", "3,000 req/min", "99.99% SLA", "metric"))
chart = BarChart(["Starter", "Growth", "Enterprise"], [Series("Sustained (req/min)", [120, 600, 3000])], "grouped", "Tier", "req/min")
followUps = FollowUpBlock([FollowUpItem("How are SLA breach credits calculated?")])`,
    `Example 2 — Compliance Comparison with Tabs & Table (NO unrelated charts):
root = Stack([header, summary, tabsBlock, inspectBtn, followUps])
header = CardHeader("Control Requirements Comparison", "Verified baseline [NIST.SP.800-53r5.pdf, p. 325]")
summary = MarkDownRenderer("**SC-7(4)** secures external telecom paths, whereas **SC-7(5)** enforces Deny by Default — Allow by Exception [NIST.SP.800-53r5.pdf, p. 325].")
tabsBlock = Tabs([TabItem("req", "Requirements", [reqTbl]), TabItem("diff", "Key Differences", [diffMd])])
reqTbl = Table([Col("Control", ["SC-7(4)", "SC-7(5)"]), Col("Mandate", ["Managed external telecom interfaces", "Deny traffic by default; allow by exception"]), Col("Page", ["p. 325", "p. 325"])])
diffMd = MarkDownRenderer("- **SC-7(4)** requires traffic flow policies for external telecom [NIST.SP.800-53r5.pdf, p. 325].\n- **SC-7(5)** denies by default and permits by exception [NIST.SP.800-53r5.pdf, p. 325].")
inspectBtn = Button("Inspect Source p. 325", @OpenSource("NIST.SP.800-53r5.pdf", 325), "secondary")
followUps = FollowUpBlock([FollowUpItem("What exceptions are permitted under SC-7(5)?")])`,
    `Example 3 — Single Policy / Control Brief (Inverted Pyramid, Zero Text-Walls):
root = Stack([header, verdict, specs, rules, details, inspectBtn, followUps])
header = CardHeader("SC-7(4) External Telecommunications", "Boundary protection baseline [NIST.SP.800-53r5.pdf, p. 325]")
verdict = Callout("info", "Bottom Line", "Organizations must route all external telecommunications through a managed interface enforcing explicit traffic flow policies.")
specs = SnippetCardBlock([SnippetCardItem("s1", IconText(Icon("shield-check", "security"), "neutral", "m", "Interface", "Managed", false, "horizontal"), BoldText("text", "Mandatory")), SnippetCardItem("s2", IconText(Icon("activity", "general"), "neutral", "m", "Exceptions", "Documented", false, "horizontal"), BoldText("text", "Reviewed"))])
rules = ListBlock([ListItem("Managed Interface", "Route every external telecom connection through a monitored boundary."), ListItem("Traffic Flow Policy", "Apply explicit allow/deny rules on each managed interface [NIST.SP.800-53r5.pdf, p. 325].")])
details = Accordion([AccordionItem("d1", "Implementation Notes & Rationale", [MarkDownRenderer("- **Scope:** Applies to voice, data, and external carrier links [NIST.SP.800-53r5.pdf, p. 325].")])])
inspectBtn = Button("Inspect Source p. 325", @OpenSource("NIST.SP.800-53r5.pdf", 325), "secondary")
followUps = FollowUpBlock([FollowUpItem("Explain SC-7(4) with an example"), FollowUpItem("Compare SC-7(4) with SC-7(5)")])`,
  ],
  additionalRules: [
    "NEVER invent numbers, dates, or facts. Every datum MUST come verbatim from [SOURCE N] and cite `[<doc_name>, p. X]` inline.",
    "NEVER write paragraphs longer than 2 sentences inside MarkDownRenderer. Prefer Callout (verdict), SnippetCardBlock (metrics), ListBlock (rules), Tabs/Table (comparisons), and Accordion (details).",
    "Only emit `BarChart` or `LineChart` when 2+ real numeric data points exist in `[SOURCE N]`.",
    "Keep `SnippetCardItem` titles/values short (1-3 words) and keep Table `Col` arrays equal length.",
    "`TextContent` `size` accepts `small` | `default` | `large` | `small-heavy` | `large-heavy`.",
    "Use `@OpenSource(docName, page)` on `Button` for source inspection and end grounded responses with `FollowUpBlock`.",
  ],
};

export default library;
