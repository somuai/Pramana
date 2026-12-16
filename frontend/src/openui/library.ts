import * as React from "react";
import {
  createLibrary,
  defineAction,
  defineComponent,
  type ComponentGroup,
  type PromptOptions,
} from "@openuidev/react-lang";
import {
  openuiChatLibrary,
  openuiLibrary,
} from "@openuidev/react-ui/genui-lib";
import { z } from "zod/v4";
import { AbstentionCalloutComponent } from "./AbstentionCallout";
import { useCitationContext } from "./citationContext";
import { transformInlineCitationsToLinks } from "./citationEnhancer";

const {
  Stack,
  Card,
  CardHeader,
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
  ListBlock,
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
    const { citations } = useCitationContext();
    const rawDesc =
      renderProps.props?.description == null
        ? ""
        : String(renderProps.props.description);
    const enrichedDesc = transformInlineCitationsToLinks(rawDesc, citations);
    const BaseComp = BaseCallout.component;
    return React.createElement(BaseComp, {
      ...renderProps,
      props: { ...renderProps.props, description: enrichedDesc },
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
    CardHeader,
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
    ListBlock,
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
  ],
  additionalRules: [
    "NEVER invent numbers, dates, or facts. Every datum MUST come verbatim from [SOURCE N] and cite `[<doc_name>, p. X]` inline.",
    "Only emit `BarChart` or `LineChart` when 2+ real numeric data points exist in `[SOURCE N]`.",
    "Keep `SnippetCardItem` titles/values short (1-3 words) and keep Table `Col` arrays equal length.",
    "`TextContent` `size` accepts `small` | `default` | `large` | `small-heavy` | `large-heavy`.",
    "Use `@OpenSource(docName, page)` on `Button` for source inspection and end grounded responses with `FollowUpBlock`.",
  ],
};

export default library;
