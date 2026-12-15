import { z } from "zod/v4";
import { createLibrary, defineComponent } from "@openuidev/react-lang";
import {
  AbstentionCalloutComponent,
  AnswerProseComponent,
  ComparisonTableComponent,
  MetricGridComponent,
  PolicyChecklistComponent,
} from "@/openui/components";

/**
 * Canonical OpenUI component schemas kept strictly synchronized 1-to-1 with
 * backend/app/generation/openui_spec.py (positional arg order matters).
 */

export const ComparisonTable = defineComponent({
  name: "ComparisonTable",
  description: "Structured multi-column comparison table grounded in source documents.",
  props: z.object({
    title: z.string(),
    columns: z.array(z.string()),
    rows: z.array(z.array(z.string())),
  }),
  component: ComparisonTableComponent,
});

export const MetricGrid = defineComponent({
  name: "MetricGrid",
  description: "Grid of quantitative metrics, SLAs, limits, or cost figures.",
  props: z.object({
    metrics: z.array(
      z.object({
        label: z.string(),
        value: z.string(),
        unit: z.string().nullish(),
        status: z.enum(["ok", "warn", "info"]).nullish(),
      }),
    ),
  }),
  component: MetricGridComponent,
});

export const PolicyChecklist = defineComponent({
  name: "PolicyChecklist",
  description: "Ordered procedural checklist or compliance action items with citations.",
  props: z.object({
    title: z.string(),
    items: z.array(
      z.object({
        step: z.string(),
        owner: z.string().nullish(),
        citation: z.string().nullish(),
      }),
    ),
  }),
  component: PolicyChecklistComponent,
});

export const AbstentionCallout = defineComponent({
  name: "AbstentionCallout",
  description: "Stage-1 or Stage-2 refusal callout when evidence is insufficient.",
  props: z.object({
    title: z.string(),
    reason: z.string(),
    closestDocs: z.array(z.string()),
  }),
  component: AbstentionCalloutComponent,
});

export const AnswerProse = defineComponent({
  name: "AnswerProse",
  description:
    "Root knowledge response container with optional title/proseMarkdown and child blocks.",
  props: z.object({
    title: z.string().nullish(),
    proseMarkdown: z.string().nullish(),
    blocks: z
      .array(
        z.union([
          ComparisonTable.ref,
          MetricGrid.ref,
          PolicyChecklist.ref,
          AbstentionCallout.ref,
        ]),
      )
      .nullish(),
  }),
  component: AnswerProseComponent,
});

export const pramanaLibrary = createLibrary({
  root: "AnswerProse",
  components: [
    AnswerProse,
    ComparisonTable,
    MetricGrid,
    PolicyChecklist,
    AbstentionCallout,
  ],
});
