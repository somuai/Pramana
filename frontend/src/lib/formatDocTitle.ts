/**
 * Format raw corpus filenames (e.g. `01_infosec_access_control_policy.pdf`) into
 * clean editorial titles while preserving exact underlying doc_name for citation lookups.
 */

const KNOWN_TITLES: Record<string, string> = {
  "01_infosec_access_control_policy.pdf": "Infosec & Access Control Policy",
  "02_incident_response_dr_runbook.pdf": "Incident Response & DR Runbook",
  "03_cloud_finops_governance.pdf": "Cloud FinOps Governance",
  "04_remote_work_expense_sop.pdf": "Remote Work & Expense SOP",
  "05_vendor_risk_soc2_controls.pdf": "Vendor Risk & SOC 2 Controls",
  "06_api_rate_limits_sla_tiers.txt": "API Rate Limits & SLA Tiers",
  "07_employee_onboarding_hardware_sop.txt": "Employee Onboarding & Hardware SOP",
  "08_data_retention_gdpr_policy.pdf": "Data Retention & GDPR Policy",
  "09_production_change_management_sop.txt": "Production Change Management SOP",
  "10_enterprise_ai_grounding_policy.pdf": "Enterprise AI Grounding Policy",
  "11_karmachari_avkash_vyay_niti.pdf": "कर्मचारी अवकाश एवं व्यय नीति",
  "12_data_gopinayata_suraksha_manak.txt": "डेटा गोपनीयता एवं सुरक्षा मानक",
  "13_tathya_suraksha_niti.pdf": "তথ্য নিরাপত্তা ও অ্যাক্সেস নীতি",
  "14_cloud_vyay_vendor_guide.txt": "ক্লাউড ব্যয় ও ভেন্ডর নির্দেশিকা",
  "NIST.SP.800-53r5.pdf": "NIST SP 800-53 Rev. 5",
  "RIL-Integrated-Annual-Report-2025-26.pdf": "Reliance Annual Report 2025–26",
  "wellarchitected-framework.pdf": "AWS Well-Architected Framework",
};

const ACRONYMS = new Set([
  "ai",
  "api",
  "ar",
  "aws",
  "dr",
  "fy",
  "gdpr",
  "hr",
  "iso",
  "it",
  "mfa",
  "nist",
  "rpo",
  "rto",
  "sla",
  "soc",
  "soc2",
  "sop",
  "sp",
  "sso",
]);

export function formatDocTitle(filename: string): string {
  const clean = filename.trim();
  if (!clean) return "Untitled Document";
  if (KNOWN_TITLES[clean]) {
    return KNOWN_TITLES[clean];
  }
  const stem = clean
    .replace(/\.(pdf|txt|md)$/i, "")
    .replace(/^\d+[_-]+/, "");
  const words = stem
    .split(/[._-]+/)
    .filter(Boolean)
    .map((word) => {
      const lower = word.toLowerCase();
      if (ACRONYMS.has(lower)) {
        return lower === "soc2" ? "SOC 2" : lower.toUpperCase();
      }
      return lower.charAt(0).toUpperCase() + lower.slice(1);
    });
  return words.join(" ") || clean;
}

/** Normalize inline citation brackets emitted in metric units or checklist items. */
export function formatCitationRef(raw: string, docIndexMap?: Map<string, number>): string {
  const match = raw.match(/\[([^,\]]+),\s*p\.\s*(\d+)\]/i);
  if (!match) return raw;
  const docName = match[1].trim();
  const page = Number(match[2]);
  if (docIndexMap) {
    const slot = docIndexMap.get(`${docName}::${page}`);
    if (slot) return `[${slot}] · p. ${page}`;
  }
  return `${formatDocTitle(docName)} · p. ${page}`;
}
