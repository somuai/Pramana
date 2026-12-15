"""Deterministic 14-document multilingual enterprise seed corpus generator.

Generates 10 English, 2 Hindi (Devanagari), and 2 Bengali multi-page PDF/TXT
documents using PyMuPDF Story (HarfBuzz + Noto Sans scripts) for clean Unicode
shaping and accurate page/section extraction.
"""

from __future__ import annotations

import argparse
import asyncio
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import fitz  # PyMuPDF


@dataclass(frozen=True)
class SeedPage:
    heading: str
    paragraphs: tuple[str, ...]


@dataclass(frozen=True)
class SeedDoc:
    filename: str
    title: str
    language: str
    header_label: str
    pages: tuple[SeedPage, ...]


SEED_DOCUMENTS: tuple[SeedDoc, ...] = (
    SeedDoc(
        filename="01_infosec_access_control_policy.pdf",
        title="Information Security & Access Control Policy",
        language="en",
        header_label="PRAMANA ENTERPRISE CORP | INFOSEC-POL-001 | CONFIDENTIAL",
        pages=(
            SeedPage(
                heading="1. Identity, Authentication & MFA Standards",
                paragraphs=(
                    "All corporate workforce identities are governed through centralized SAML 2.0 and OIDC Single Sign-On (SSO). Password-only authentication is strictly prohibited across every production, staging, and SaaS control plane.",
                    "Hardware-backed FIDO2 / WebAuthn security keys are mandatory for privileged administrative consoles, AWS IAM Identity Center roles, Kubernetes cluster access, and source code repository owners. Standard corporate users may enroll FIDO2 keys or platform passkeys.",
                    "Standard SSO web sessions expire after 8 hours of wall-clock duration or 60 minutes of idle inactivity. Privileged administrative and production bastion sessions are capped at a strict 2-hour maximum lifetime with mandatory re-authentication.",
                ),
            ),
            SeedPage(
                heading="2. Role-Based & Attribute-Based Access Control",
                paragraphs=(
                    "Access grants follow least-privilege Role-Based Access Control (RBAC) supplemented by Attribute-Based Access Control (ABAC) tags enforcing environment isolation (`env=prod` vs `env=staging`) and regional data residency.",
                    "Standing write access to production databases is prohibited. Engineers requesting production database diagnostics must initiate an ephemeral Just-In-Time (JIT) elevation request audited in Slack and PagerDuty, auto-revoking after 60 minutes.",
                    "Quarterly user access recertification is enforced for every system handling customer data or financial ledgers. Uncertified entitlements are automatically suspended after 7 calendar days.",
                ),
            ),
            SeedPage(
                heading="3. Break-Glass Emergency Accounts & Credential Rotation",
                paragraphs=(
                    "Emergency break-glass root credentials are stored in split-custody hardware vaults requiring two-person M-of-N quorum approval from the VP of Security and Chief Architect.",
                    "Any break-glass credential activation triggers an immediate Sev-1 security alert, expires automatically within 24 hours, and requires full credential rotation plus a post-incident audit review within 48 hours.",
                    "Service API tokens and machine-to-machine certificates rotate automatically every 90 days via short-lived OIDC workload federation; static long-lived IAM access keys are blocked by SCP guardrails.",
                ),
            ),
        ),
    ),
    SeedDoc(
        filename="02_incident_response_dr_runbook.pdf",
        title="Incident Response & Disaster Recovery Runbook",
        language="en",
        header_label="PRAMANA SRE | IR-DR-RUNBOOK-002 | INTERNAL",
        pages=(
            SeedPage(
                heading="1. Incident Severity Classification & Response SLAs",
                paragraphs=(
                    "Sev-1 (Critical Outage or Confirmed Data Breach): Requires on-call acknowledgement within 5 minutes, incident bridge launch within 10 minutes, CISO escalation within 15 minutes for security events, and external customer status updates every 30 minutes.",
                    "Sev-2 (Major Feature Degradation): Requires acknowledgement within 15 minutes, engineering mitigation bridge within 30 minutes, and stakeholder updates every 60 minutes until resolved.",
                    "Sev-3 (Minor Non-Blocking Defect) and Sev-4 (Cosmetic/Low Impact) require triage within 4 business hours and 2 business days respectively. Blameless Post-Incident Reviews (RCAs) are due within 24 hours for Sev-1 and 72 hours for Sev-2.",
                ),
            ),
            SeedPage(
                heading="2. Recovery Point & Recovery Time Objectives (RPO/RTO)",
                paragraphs=(
                    "Tier-0 Mission-Critical Services (Authentication, Vector Query API, Billing Ledger): Maximum Recovery Point Objective (RPO) is 5 minutes using continuous WAL archiving, and maximum Recovery Time Objective (RTO) is 15 minutes via Multi-AZ automated failover.",
                    "Tier-1 Core Enterprise Services (Batch Ingestion Workers, Analytics Warehouse): Maximum RPO is 1 hour and maximum RTO is 4 hours.",
                    "Tier-2 Internal Tooling & Sandbox Environments: RPO is 24 hours via nightly encrypted snapshots and RTO is 24 hours.",
                ),
            ),
            SeedPage(
                heading="3. Quarterly Failover Drills & Backup Verification",
                paragraphs=(
                    "SRE conducts live regional failover and database restore drills once every calendar quarter. Automated backup integrity checks restore production PostgreSQL snapshots into an isolated verification VPC weekly to validate `pgvector` HNSW index consistency.",
                    "Every drill records actual measured RTO, data-loss delta, and runbook drift. Any deviation exceeding 20% above target RTO generates a P1 remediation action item tracked to closure within 14 days.",
                ),
            ),
        ),
    ),
    SeedDoc(
        filename="03_cloud_finops_governance.pdf",
        title="Cloud FinOps & AI Cost Governance Standard",
        language="en",
        header_label="PRAMANA FINOPS | FINOPS-STD-003 | INTERNAL",
        pages=(
            SeedPage(
                heading="1. Vector Store Architecture Economics (pgvector vs OpenSearch)",
                paragraphs=(
                    "For corpora below 10 million vectors per tenant, Pramana standardizes on PostgreSQL 17 with `pgvector` `halfvec(384)` HNSW indexes rather than AWS OpenSearch Serverless.",
                    "AWS OpenSearch Serverless enforces a minimum 4-OCU baseline (2 indexing + 2 search OCUs), creating an irreducible floor of approximately $350 per month per isolated collection even at zero query traffic. Consolidating hybrid vector + lexical search into existing PostgreSQL `halfvec` eliminates dedicated search cluster overhead (~$320/month saved per non-prod environment) and halves vector RAM consumption via 16-bit half-precision storage.",
                ),
            ),
            SeedPage(
                heading="2. LLM Gateway Routing & Token Budget Controls",
                paragraphs=(
                    "Production VPC workloads default to Amazon Bedrock `amazon.nova-2-lite-v1:0` over PrivateLink, with optional lightweight routing to `amazon.nova-micro-v1:0` for simple classification. Developer local sandboxes use Gemini `gemini-3.5-flash-lite` (`thinking_level=minimal`).",
                    "Every request enforces a hard 32,000-token input+output circuit breaker and 4,096 max output tokens. Pre-LLM Stage-1 abstention short-circuits out-of-scope queries at $0.00 LLM cost, while Tier-1/Tier-2 Redis caching reduces repeated LLM spend by 60–85%.",
                ),
            ),
            SeedPage(
                heading="3. Mandatory Cloud Tagging & Budget Alerts",
                paragraphs=(
                    "Every cloud resource must carry four mandatory tags: `cost-center`, `owner`, `env`, and `service`. Untagged compute instances are quarantined after 48 hours.",
                    "Automated FinOps budget alerts fire to engineering leads and finance Slack channels at 80% forecasted monthly spend and trigger soft quota throttling at 100% spend unless a VP FinOps override is approved.",
                ),
            ),
        ),
    ),
    SeedDoc(
        filename="04_remote_work_expense_sop.pdf",
        title="Remote Work & Expense Reimbursement SOP",
        language="en",
        header_label="PRAMANA PEOPLE OPS | HR-SOP-004 | WORKFORCE",
        pages=(
            SeedPage(
                heading="1. Home Office Ergonomics & Internet Allowances",
                paragraphs=(
                    "Full-time remote and hybrid employees receive a one-time $1,200 home office ergonomics stipend covering desk, chair, monitor, and lighting, eligible for refresh once every 3 years.",
                    "Employees also receive a recurring $75 per month high-speed internet and mobile connectivity allowance paid automatically via monthly payroll without receipt uploads.",
                ),
            ),
            SeedPage(
                heading="2. Business Travel, Meals & Submission Deadlines",
                paragraphs=(
                    "Business travel meal reimbursements are capped at $85 per day for domestic trips and $120 per day for international travel. Alcohol, personal entertainment, and first-class airfare are non-reimbursable.",
                    "Itemized receipts must be submitted in Concur within 30 calendar days of transaction settlement. Expenses under $500 require direct manager approval; claims between $500 and $2,500 require Director approval; claims above $2,500 require VP Finance sign-off.",
                ),
            ),
        ),
    ),
    SeedDoc(
        filename="05_vendor_risk_soc2_controls.pdf",
        title="Vendor Risk Management & SOC 2 Controls",
        language="en",
        header_label="PRAMANA GRC | VRM-SOC2-005 | COMPLIANCE",
        pages=(
            SeedPage(
                heading="1. Third-Party Vendor Tiering & Audit Requirements",
                paragraphs=(
                    "Tier-1 Critical Vendors (storing or processing customer PII, PHI, or authentication tokens) must maintain a current SOC 2 Type II report or ISO/IEC 27001 certification reviewed annually by Security GRC.",
                    "All Tier-1 vendors must undergo annual independent penetration testing conducted by a CREST-certified or equivalent accredited firm and remediate critical findings within 15 days and high findings within 30 days.",
                ),
            ),
            SeedPage(
                heading="2. Cryptographic Transport, Storage & Subprocessors",
                paragraphs=(
                    "Vendor systems handling Pramana data must enforce AES-256-GCM encryption at rest with customer-managed KMS rotation and TLS 1.3 (minimum TLS 1.2 strong cipher suites) in transit.",
                    "Data Processing Addendums (DPAs) mandate at least 30 calendar days advance written notice before onboarding or modifying any subprocessor, granting Pramana right to object on security grounds.",
                ),
            ),
            SeedPage(
                heading="3. AI Subprocessor Zero-Training & Residency Guarantees",
                paragraphs=(
                    "Enterprise LLM providers (AWS Bedrock VPC PrivateLink endpoints and Google Cloud/AI enterprise agreements) are contractually bound to zero data retention for model training.",
                    "Prompt payloads and retrieved document chunks must never be transmitted to unapproved consumer AI endpoints or free public playgrounds.",
                ),
            ),
        ),
    ),
    SeedDoc(
        filename="06_api_rate_limits_sla_tiers.txt",
        title="API Rate Limiting & Enterprise SLA Tiers",
        language="en",
        header_label="PRAMANA PLATFORM",
        pages=(
            SeedPage(
                heading="1. Tiered Rate Limits & Burst Quotas",
                paragraphs=(
                    "Starter Tier: 120 requests per minute sustained, burst allowance up to 180 requests per minute, maximum 2 concurrent WebSocket streams per tenant, 99.5% monthly uptime target.",
                    "Growth Tier: 600 requests per minute sustained, burst allowance up to 1,000 requests per minute, maximum 15 concurrent WebSocket streams, 99.9% monthly uptime target.",
                    "Enterprise Tier: 3,000 requests per minute sustained, burst allowance up to 6,000 requests per minute, dedicated 100+ WebSocket stream pool, and 99.99% monthly uptime SLA.",
                ),
            ),
            SeedPage(
                heading="2. Uptime SLA Credit Schedule",
                paragraphs=(
                    "For Enterprise Tier customers, monthly availability between 99.9% and 99.99% qualifies for a 10% service credit; availability between 99.0% and 99.9% qualifies for a 25% service credit; availability below 99.0% qualifies for a 50% service credit.",
                    "SLA credit claims must be filed via the support portal within 30 days of the end of the affected billing month.",
                ),
            ),
            SeedPage(
                heading="3. Client Backoff & Retry-After Protocol",
                paragraphs=(
                    "Rate-limited HTTP responses return status code 429 Too Many Requests along with `Retry-After` (seconds) and `X-RateLimit-Remaining` headers.",
                    "Clients must implement truncated exponential backoff with full jitter starting at 250ms and capping at 32 seconds; tight retry loops without backoff risk temporary IP WAF throttling.",
                ),
            ),
        ),
    ),
    SeedDoc(
        filename="07_employee_onboarding_hardware_sop.txt",
        title="Employee Onboarding & Hardware Lifecycle SOP",
        language="en",
        header_label="PRAMANA IT OPS",
        pages=(
            SeedPage(
                heading="1. Standard Hardware Provisioning & Day-1 Access",
                paragraphs=(
                    "Engineering and Data Science hires receive a 14-inch MacBook Pro (Apple Silicon M4 Pro, 24 GB unified memory, 512 GB encrypted SSD) enrolled in Jamf MDM with FileVault enabled.",
                    "Operations, Finance, and GTM hires receive a 13-inch MacBook Air (16 GB unified memory, 512 GB SSD). Okta SSO accounts are provisioned and activated within 4 hours of Day-1 start.",
                    "Every new hire must complete Mandatory Security Awareness and Data Privacy training within 14 calendar days of start date; uncompleted training pauses non-essential production repository invites.",
                ),
            ),
            SeedPage(
                heading="2. Hardware Refresh & Offboarding Device Wipe",
                paragraphs=(
                    "Corporate laptops follow a standard 36-month lifecycle refresh policy; damaged devices covered under AppleCare+ Enterprise receive same-day loaner dispatch in major hubs.",
                    "Upon employee offboarding or involuntary termination, IT Security revokes Okta/IAM sessions immediately and issues a remote MDM lock and cryptographic disk wipe command within 2 hours.",
                ),
            ),
        ),
    ),
    SeedDoc(
        filename="08_data_retention_gdpr_policy.pdf",
        title="Data Retention & GDPR Cryptographic Erasure Policy",
        language="en",
        header_label="PRAMANA LEGAL & PRIVACY | PRIV-POL-008 | COMPLIANCE",
        pages=(
            SeedPage(
                heading="1. Retention Schedules by Data Classification",
                paragraphs=(
                    "Security audit logs, IAM authentication trails, and `query_logs` telemetry metadata are retained for 7 years in immutable WORM S3 Object Lock storage to satisfy SOC 2 and regulatory audits.",
                    "Customer-uploaded knowledge corpus documents remain stored while the tenant subscription is active. Following tenant contract termination, documents enter a 30-day soft-delete recovery grace period before irreversible cryptographic erasure completes within 45 days.",
                ),
            ),
            SeedPage(
                heading="2. GDPR DSAR SLAs & Ephemeral Cache Governance",
                paragraphs=(
                    "Data Subject Access Requests (DSARs) and Right-to-Erasure requests under GDPR Article 17 and India DPDP Act must be verified and fulfilled within 30 calendar days.",
                    "Redis 7 response caches are strictly ephemeral with a maximum 24-hour TTL, scoped by `v{corpus_version}:{lang}:` namespace, and prohibited from persisting raw unmasked PII outside encrypted tenant boundaries.",
                ),
            ),
        ),
    ),
    SeedDoc(
        filename="09_production_change_management_sop.txt",
        title="Production Change Management & Canary Rollback SOP",
        language="en",
        header_label="PRAMANA RELEASE ENG",
        pages=(
            SeedPage(
                heading="1. Change Categories & Approval Gates",
                paragraphs=(
                    "Standard Changes (pre-approved automated dependency patches, static UI copy updates) require passing CI checks and 1 peer approval. Normal Changes (API schema updates, retrieval pipeline changes) require 2 independent CODEOWNERS approvals and a documented rollback plan.",
                    "Emergency Changes (active Sev-1 mitigation) may deploy with 1 Incident Commander + 1 Domain Lead synchronous approval, followed by formal ticket reconciliation within 24 hours.",
                ),
            ),
            SeedPage(
                heading="2. Progressive Canary Rollout & Freeze Windows",
                paragraphs=(
                    "Production backend deployments progress through automated canary stages: 5% traffic for 15 minutes, 25% traffic for 15 minutes, then 100% rollout (45 minutes total).",
                    "Automatic rollback triggers immediately if HTTP 5xx error rate exceeds 0.5% or P95 API latency exceeds 400ms for 3 consecutive minutes. Non-emergency production deploys freeze every Friday after 14:00 UTC until Monday 06:00 UTC.",
                ),
            ),
        ),
    ),
    SeedDoc(
        filename="10_enterprise_ai_grounding_policy.pdf",
        title="Enterprise AI Acceptable Use & Grounding Policy",
        language="en",
        header_label="PRAMANA AI GOVERNANCE | AI-POL-010 | INTERNAL",
        pages=(
            SeedPage(
                heading="1. Mandatory Grounding & Citation Integrity",
                paragraphs=(
                    "All internal enterprise AI assistants must operate under strict Retrieval-Augmented Grounding: factual assertions must map directly to retrieved corpus chunks and cite exact document names and page numbers in `[doc_name, p. X]` format.",
                    "Open-ended speculation or fabrication of policy clauses, SLA credits, or financial figures is strictly forbidden. Any inline citation pointing outside the verified top-5 retrieved set must be stripped before presentation.",
                ),
            ),
            SeedPage(
                heading="2. Two-Stage Hallucination Control & Red-Teaming",
                paragraphs=(
                    "Stage 1 Pre-LLM Abstention Gate short-circuits queries whose maximum cross-encoder rerank score falls below `ABSTENTION_THRESHOLD`, preventing wasted LLM spend and ungrounded generation.",
                    "Stage 2 LLM Guardrail instructs the model to emit `INSUFFICIENT_EVIDENCE` whenever retrieved sources lack definitive evidence. AI Governance executes quarterly multilingual red-teaming audits across English, Hindi, and Bengali prompts.",
                ),
            ),
        ),
    ),
    SeedDoc(
        filename="11_karmachari_avkash_vyay_niti.pdf",
        title="कर्मचारी अवकाश एवं व्यय प्रतिपूर्ति नीति",
        language="hi",
        header_label="प्रमाणा मानव संसाधन | HR-HI-011 | आंतरिक नीति",
        pages=(
            SeedPage(
                heading="1. वार्षिक, आकस्मिक एवं पारिवारिक अवकाश नियम",
                paragraphs=(
                    "सभी पूर्णकालिक कर्मचारियों को प्रति कैलेंडर वर्ष 18 सवैतनिक अर्जित अवकाश (Earned Leave) तथा 12 आकस्मिक एवं चिकित्सा अवकाश (Casual/Sick Leave) प्रदान किए जाते हैं। अधिकतम 30 अर्जित अवकाश अगले वर्ष में आगे ले जाए जा सकते हैं।",
                    "मातृत्व अवकाश 26 सप्ताह (पूर्ण वेतन सहित) तथा पितृत्व अवकाश 15 कार्य दिवस निर्धारित है। अवकाश आवेदन कम से कम 3 कार्य दिवस पूर्व HR पोर्टल पर प्रस्तुत करना अनिवार्य है।",
                ),
            ),
            SeedPage(
                heading="2. यात्रा भत्ता, इंटरनेट सहायता एवं बिल सीमा",
                paragraphs=(
                    "घरेलू व्यावसायिक यात्रा के दौरान भोजन एवं दैनिक व्यय की अधिकतम सीमा ₹3,500 प्रति दिन निर्धारित है। रिमोट कार्य करने वाले कर्मचारियों को प्रति माह ₹1,500 इंटरनेट सहायता सीधे वेतन के साथ दी जाती है।",
                    "सभी यात्रा एवं कार्यालयी व्यय के मूल बिल यात्रा समाप्ति के 15 दिनों के भीतर पोर्टल पर अपलोड करना अनिवार्य है। ₹25,000 से अधिक के व्यय के लिए विभाग प्रमुख (Director) की पूर्व स्वीकृति आवश्यक है।",
                ),
            ),
        ),
    ),
    SeedDoc(
        filename="12_data_gopinayata_suraksha_manak.txt",
        title="डेटा गोपनीयता एवं साइबर सुरक्षा मानक",
        language="hi",
        header_label="प्रमाणा साइबर सुरक्षा",
        pages=(
            SeedPage(
                heading="1. एन्क्रिप्शन एवं अभिगम सुरक्षा मानक",
                paragraphs=(
                    "कंपनी के सभी संवेदनशील डेटाबेस और बैकअप स्टोरेज पर AES-256 एन्क्रिप्शन तथा नेटवर्क संचार पर TLS 1.3 अनिवार्य रूप से लागू है।",
                    "किसी भी प्रशासनिक पैनल या उत्पादन सर्वर में FIDO2 मल्टी-फैक्टर प्रमाणीकरण (MFA) के बिना लॉगिन पूर्णतः वर्जित है। सभी API टोकन और सेवा पासवर्ड प्रत्येक 90 दिनों में स्वचालित रूप से रोटेट किए जाते हैं।",
                ),
            ),
            SeedPage(
                heading="2. सुरक्षा घटना रिपोर्टिंग एवं डेटा विलोपन नियम",
                paragraphs=(
                    "किसी भी गंभीर साइबर सुरक्षा घटना (Sev-1) की सूचना पता चलने के 15 मिनट के भीतर मुख्य सूचना सुरक्षा अधिकारी (CISO) और सुरक्षा संचालन केंद्र को देना अनिवार्य है।",
                    "ग्राहक द्वारा खाता बंद करने या DPDP/GDPR विलोपन अनुरोध प्राप्त होने के 30 दिनों के भीतर सभी व्यक्तिगत डेटा को सुरक्षित और अपरिवर्तनीय रूप से मिटा दिया जाता है।",
                ),
            ),
        ),
    ),
    SeedDoc(
        filename="13_tathya_suraksha_niti.pdf",
        title="তথ্য সুরক্ষা ও অ্যাক্সেস নিয়ন্ত্রণ নীতিমালা",
        language="bn",
        header_label="প্রমাণ এন্টারপ্রাইজ | SEC-BN-013 | অভ্যন্তরীণ নীতি",
        pages=(
            SeedPage(
                heading="1. অ্যাক্সেস নিয়ন্ত্রণ ও মাল্টি-ফ্যাক্টর প্রমাণীকরণ",
                paragraphs=(
                    "প্রমাণ এন্টারপ্রাইজের সকল কর্মী এবং প্রোডাকশন সিস্টেমের জন্য FIDO2 বা হার্ডওয়্যার ভিত্তিক মাল্টি-ফ্যাক্টর প্রমাণীকরণ (MFA) বাধ্যতামূলক। শুধুমাত্র পাসওয়ার্ড ব্যবহার করে কোনো প্রোডাকশন সিস্টেমে প্রবেশ করা সম্পূর্ণ নিষিদ্ধ।",
                    "প্রিভিলেজড অ্যাডমিন সেশনের সর্বোচ্চ মেয়াদ ২ ঘণ্টা এবং সাধারণ কর্মচারী SSO সেশনের মেয়াদ ৮ ঘণ্টা নির্ধারিত। প্রতিটি প্রোডাকশন ডাটাবেস অ্যাক্সেসের জন্য জাস্ট-ইন-টাইম (JIT) অনুমোদন ৬০ মিনিটের মধ্যে স্বয়ংক্রিয়ভাবে বাতিল হয়।",
                ),
            ),
            SeedPage(
                heading="2. নিরাপত্তা ঘটনা প্রতিক্রিয়া ও কমপ্লায়েন্স",
                paragraphs=(
                    "Sev-1 নিরাপত্তা ঘটনা শনাক্ত হওয়ার ৫ মিনিটের মধ্যে অন-কল টিমের স্বীকৃতি, ১০ মিনিটের মধ্যে ওয়ার-রুম চালু এবং ১৫ মিনিটের মধ্যে CISO-কে অবহিত করা বাধ্যতামূলক। ঘটনার মূল কারণ বিশ্লেষণ (RCA) ২৪ ঘণ্টার মধ্যে জমা দিতে হবে।",
                    "গুরুত্বপূর্ণ ভেন্ডরদের প্রতি বছর স্বীকৃত নিরীক্ষকের মাধ্যমে পেনিট্রেশন টেস্টিং এবং হালনাগাদ SOC 2 Type II সনদ বজায় রাখতে হবে।",
                ),
            ),
        ),
    ),
    SeedDoc(
        filename="14_cloud_vyay_vendor_guide.txt",
        title="ক্লাউড খরচ ও ভেন্ডর কমপ্লায়েন্স গাইড",
        language="bn",
        header_label="প্রমাণ ফিনঅপস ও গভর্ন্যান্স",
        pages=(
            SeedPage(
                heading="1. ভেক্টর ডাটাবেস খরচ ও বাজেট সতর্কতা",
                paragraphs=(
                    "১ কোটির কম ভেক্টরের জন্য OpenSearch Serverless (ন্যূনতম প্রায় $350 প্রতি মাস খরচ) এর পরিবর্তে PostgreSQL 17-এর pgvector halfvec সূচক ব্যবহার করা বাধ্যতামূলক, যা ডেভ ও স্টেজিং পরিবেশে মাসে প্রায় $320 সাশ্রয় করে।",
                    "প্রতিটি ক্লাউড প্রজেক্টে নির্ধারিত মাসিক বাজেটের ৮০% খরচ হলে স্বয়ংক্রিয় সতর্কবার্তা এবং ১০০% সীমায় পৌঁছালে কোটা সীমিতকরণ সক্রিয় হয়।",
                ),
            ),
            SeedPage(
                heading="2. ক্যানারি রোলআউট ও ভেন্ডর নোটিশ নিয়ম",
                paragraphs=(
                    "প্রোডাকশন পরিবর্তনগুলো ক্যানারি ধাপে ৫%, ২৫% এবং ১০০% ট্রাফিকে মোট ৪৫ মিনিটে রোলআউট করা হয়; 5xx ত্রুটি ০.৫% ছাড়ালে স্বয়ংক্রিয়ভাবে রোলব্যাক হয়।",
                    "কোনো ভেন্ডর নতুন সাবপ্রসেসর যুক্ত বা পরিবর্তন করতে চাইলে কমপক্ষে ৩০ দিন আগে লিখিত নোটিশ প্রদান করা চুক্তিগতভাবে বাধ্যতামূলক।",
                ),
            ),
        ),
    ),
)


def _font_family_for_lang(language: str) -> str:
    if language == "hi":
        return '"Noto Sans Devanagari", "Noto Sans", sans-serif'
    if language == "bn":
        return '"Noto Sans Bengali", "Noto Sans", sans-serif'
    return '"Noto Sans", "DejaVu Sans", sans-serif'


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


@lru_cache(maxsize=1)
def _load_pdf_fonts() -> dict[str, tuple[fitz.Font, fitz.Font]]:
    """Load Noto Sans regular/bold fonts for Latin, Devanagari, and Bengali with fallback."""
    noto_dir = Path("/usr/share/fonts/truetype/noto")
    specs = {
        "en": ("NotoSans-Regular.ttf", "NotoSans-Bold.ttf", "helv", "hebo"),
        "hi": ("NotoSansDevanagari-Regular.ttf", "NotoSansDevanagari-Bold.ttf", "helv", "hebo"),
        "bn": ("NotoSansBengali-Regular.ttf", "NotoSansBengali-Bold.ttf", "helv", "hebo"),
    }
    loaded: dict[str, tuple[fitz.Font, fitz.Font]] = {}
    for lang, (reg_file, bold_file, fb_reg, fb_bold) in specs.items():
        reg_path = noto_dir / reg_file
        bold_path = noto_dir / bold_file
        reg_font = fitz.Font(fontfile=str(reg_path)) if reg_path.is_file() else fitz.Font(fb_reg)
        bold_font = fitz.Font(fontfile=str(bold_path)) if bold_path.is_file() else fitz.Font(fb_bold)
        loaded[lang] = (reg_font, bold_font)
    return loaded


def _split_font_runs(
    text: str,
    primary_font: fitz.Font,
    fallback_fonts: tuple[fitz.Font, ...],
) -> list[tuple[str, fitz.Font]]:
    """Split text into contiguous runs matched to fonts that contain each glyph."""
    runs: list[tuple[str, fitz.Font]] = []
    cur_chars: list[str] = []
    cur_font: fitz.Font | None = None

    for ch in text:
        cp = ord(ch)
        chosen = primary_font if (cp >= 128 and primary_font.has_glyph(cp)) else None
        if chosen is None:
            for fb in fallback_fonts:
                if fb.has_glyph(cp):
                    chosen = fb
                    break
        if chosen is None:
            chosen = primary_font

        if cur_font is None or chosen is cur_font:
            cur_font = chosen
            cur_chars.append(ch)
        else:
            runs.append(("".join(cur_chars), cur_font))
            cur_chars = [ch]
            cur_font = chosen

    if cur_chars and cur_font is not None:
        runs.append(("".join(cur_chars), cur_font))
    return runs


def _measure_text_width(
    text: str,
    fontsize: float,
    primary_font: fitz.Font,
    fallback_fonts: tuple[fitz.Font, ...],
) -> float:
    return sum(
        font.text_length(segment, fontsize=fontsize)
        for segment, font in _split_font_runs(text, primary_font, fallback_fonts)
    )


def _wrap_lines(
    text: str,
    max_width: float,
    fontsize: float,
    primary_font: fitz.Font,
    fallback_fonts: tuple[fitz.Font, ...],
) -> list[str]:
    words = _nfc(text).split(" ")
    lines: list[str] = []
    current: list[str] = []
    current_w = 0.0
    space_w = _measure_text_width(" ", fontsize, primary_font, fallback_fonts)

    for word in words:
        word_w = _measure_text_width(word, fontsize, primary_font, fallback_fonts)
        if current and current_w + space_w + word_w > max_width:
            lines.append(" ".join(current))
            current = [word]
            current_w = word_w
        else:
            current_w += (space_w if current else 0.0) + word_w
            current.append(word)
    if current:
        lines.append(" ".join(current))
    return lines


def _draw_wrapped_text(
    tw: fitz.TextWriter,
    x: float,
    y: float,
    max_width: float,
    text: str,
    fontsize: float,
    primary_font: fitz.Font,
    fallback_fonts: tuple[fitz.Font, ...],
    line_height: float = 1.48,
) -> float:
    for line in _wrap_lines(text, max_width, fontsize, primary_font, fallback_fonts):
        cx = x
        for segment, font in _split_font_runs(line, primary_font, fallback_fonts):
            tw.append((cx, y), segment, font=font, fontsize=fontsize)
            cx += font.text_length(segment, fontsize=fontsize)
        y += fontsize * line_height
    return y


def _write_pdf(seed: SeedDoc, out_path: Path) -> None:
    """Render deterministic multi-page PDF via TextWriter + Noto fonts for clean ToUnicode."""
    page_rect = fitz.paper_rect("a4")
    margin_x = 52.0
    max_width = page_rect.width - (2.0 * margin_x)

    fonts = _load_pdf_fonts()
    en_reg, en_bold = fonts["en"]
    hi_reg, hi_bold = fonts["hi"]
    bn_reg, bn_bold = fonts["bn"]
    prim_reg, prim_bold = fonts.get(seed.language, (en_reg, en_bold))

    reg_fallbacks = (en_reg, hi_reg, bn_reg)
    bold_fallbacks = (en_bold, hi_bold, bn_bold)

    doc = fitz.open()
    try:
        total_pages = len(seed.pages)
        for idx, seed_page in enumerate(seed.pages, start=1):
            page = doc.new_page(width=page_rect.width, height=page_rect.height)
            tw = fitz.TextWriter(page.rect)

            # Repeated header and footer to test automated margin stripping
            _draw_wrapped_text(
                tw, margin_x, 34.0, max_width, seed.header_label, 8.0, prim_reg, reg_fallbacks
            )
            footer = f"Page {idx} of {total_pages} | {seed.filename}"
            _draw_wrapped_text(
                tw, margin_x, page_rect.height - 26.0, max_width, footer, 8.0, en_reg, reg_fallbacks
            )

            y = 76.0
            if idx == 1:
                y = _draw_wrapped_text(
                    tw, margin_x, y, max_width, seed.title, 16.0, prim_bold, bold_fallbacks, 1.35
                )
                y += 8.0

            y = _draw_wrapped_text(
                tw, margin_x, y, max_width, seed_page.heading, 13.0, prim_bold, bold_fallbacks, 1.4
            )
            y += 6.0

            for para in seed_page.paragraphs:
                y = _draw_wrapped_text(
                    tw, margin_x, y, max_width, para, 10.5, prim_reg, reg_fallbacks, 1.48
                )
                y += 7.0

            tw.write_text(page)

        doc.set_metadata(
            {
                "title": _nfc(seed.title),
                "author": "Pramana Seed Generator",
                "creationDate": "D:20260101000000Z",
                "modDate": "D:20260101000000Z",
            }
        )
        doc.save(out_path, garbage=4, deflate=True)
    finally:
        doc.close()


def _write_txt(seed: SeedDoc, out_path: Path) -> None:
    """Render deterministic UTF-8 TXT document with [PAGE N] and Markdown headings."""
    lines: list[str] = [f"# {_nfc(seed.title)}", ""]
    for idx, seed_page in enumerate(seed.pages, start=1):
        lines.append(f"[PAGE {idx}]")
        lines.append(f"## {_nfc(seed_page.heading)}")
        lines.append("")
        for para in seed_page.paragraphs:
            lines.append(_nfc(para))
            lines.append("")
    out_path.write_text("\n".join(lines).strip() + "\n", encoding="utf-8")


def validate_seed_corpus(corpus_dir: Path) -> list[Path]:
    """Verify all 14 expected seed corpus files exist and are non-empty."""
    verified: list[Path] = []
    missing: list[str] = []
    empty: list[str] = []
    for seed in SEED_DOCUMENTS:
        target = corpus_dir / seed.filename
        if not target.is_file():
            missing.append(seed.filename)
        elif target.stat().st_size == 0:
            empty.append(seed.filename)
        else:
            verified.append(target)
    if missing or empty:
        raise FileNotFoundError(
            f"Seed corpus validation failed in {corpus_dir}: missing={missing}, empty={empty}"
        )
    return verified


def generate_corpus(output_dir: Path, force: bool = False) -> list[Path]:
    """Generate all 14 EN/HI/BN documents deterministically into output_dir."""
    output_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for seed in SEED_DOCUMENTS:
        target = output_dir / seed.filename
        if target.exists() and not force:
            written.append(target)
            continue
        if seed.filename.endswith(".pdf"):
            _write_pdf(seed, target)
        else:
            _write_txt(seed, target)
        written.append(target)
    return written


async def _ingest_dir(corpus_dir: Path) -> None:
    from app.core.config import get_settings
    from app.core.db import create_db_pool
    from app.ingestion.service import ingest_document
    from app.retrieval.embedder import EmbedderService

    settings = get_settings()
    pool = await create_db_pool(settings.database_url)
    embedder = EmbedderService(
        model_name=settings.embedding_model,
        expected_dim=settings.embedding_dim,
        cache_dir=settings.fastembed_cache_path,
    )
    try:
        for path in sorted(corpus_dir.iterdir()):
            if path.is_file() and path.suffix.lower() in {".pdf", ".txt"}:
                res = await ingest_document(pool, embedder, path.name, path.read_bytes())
                print(
                    f"[seed] {res.filename} lang={res.language} pages={res.page_count} "
                    f"chunks={res.chunk_count} dedup={res.deduplicated} v={res.corpus_version}"
                )
    finally:
        await embedder.close()
        await pool.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate 14 deterministic EN/HI/BN seed docs.")
    parser.add_argument("--output-dir", type=Path, default=Path("data/corpus"))
    parser.add_argument("--force", action="store_true", help="Overwrite existing files.")
    parser.add_argument("--ingest", action="store_true", help="Ingest generated files into PostgreSQL.")
    args = parser.parse_args()

    files = generate_corpus(args.output_dir, force=args.force)
    print(f"[seed] Prepared {len(files)} seed documents in {args.output_dir}")
    if args.ingest:
        asyncio.run(_ingest_dir(args.output_dir))


if __name__ == "__main__":
    main()
