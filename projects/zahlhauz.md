# Zahlhauz

[zahlhauz.com](https://www.zahlhauz.com)

Zahlhauz is payments and auditing software for a finance team. It captures the payments a business receives and the payments it sends, and keeps them in one ledger. A vendor the business has never paid raises an alert. A change to bank details puts that vendor on hold until a person confirms the new instructions. Approved-vendor mode leaves a second approver on the path that remains. The ledger is append-only: a correction is a new entry, and history stays put.

The public site describes those controls and does not claim a compliance certification.

## The site

The marketing site is a static Astro build. AWS CDK defines the hosting in us-east-1: a DNS-validated certificate, and a private S3 bucket behind CloudFront with origin access control and security headers. DNS stays with the existing provider. The canonical host is `www`.

Continuous integration builds the site and synthesizes CloudFormation with no AWS credentials. Deploy is a manual workflow.

The `/dashboard/` path on the site is a snapshot of the product. It reads sample data in the browser and does not call a live API.

## The ledger

The service behind the product records each connected inflow and outflow as a double entry. Customer funds stay in the customer's own accounts. The platform is not the holder of those funds. Where a payment is sent on, the design uses a partner, an allowlist, and a second approver.

What the service is built from:

- Verified Stripe and Square webhooks. The raw body is stored in S3 (versioned, encrypted, Object Lock) before a FIFO queue. A Lambda normalizer publishes one canonical transaction, using an idempotency key so a retry is one entry.
- Bank files. BAI2 has its own parse path. camt.053 can be normalized as well.
- The books and the banks the product is meant to connect: Plaid, QuickBooks, Xero, NetSuite, Square, and Stripe. A connection stays behind a feature flag until that tenant's credentials exist. Turning a vendor on is a two-person action, and the change is an audit row.
- Aurora PostgreSQL Serverless v2 as the system of record. Row-level security is forced on tenant tables. Triggers reject updates and deletes of journal lines. Each entry stores a hash over the previous seal, so the chain can be rechecked.
- Reconciliation posts a clearing entry. The original lines stay.
- Amazon Cognito for sign-in. Self-service sign-up is off, and an authenticator app is required. The token carries the tenant id.
- A draft package for an accountant (statements and worksheets) that can be downloaded or shared for a limited time. Sending the return to the IRS is out of scope for this system.

Continuous integration builds, tests, and synthesizes the CDK app. It does not deploy.

## Stack

Astro and TypeScript for the site. For the service: AWS CDK, Amazon S3, CloudFront, ACM, API Gateway, AWS WAF, Lambda, SQS, EventBridge, Aurora PostgreSQL, and Amazon Cognito.
