# Caelus

[caelusapp.com](https://caelusapp.com)

Caelus is managed cloud security for coordinated automated attacks. The edge blocks the swarm. Detection watches identities and intrusion as they happen. One tenant record holds what was stopped, what was found, and what is still open. Client CloudFormation launches the firewall and the detectors in that client's own AWS account, and the findings post into Caelus.

## What a tenant sees

The dashboard is scoped to one organization. The Demo Tenant is labeled sample data, including on export, so a demo file stays a demo. There is no public sign-up. Someone at Caelus creates the account and invites the users.

The record covers:

- Edge blocks: bot control, rate limits, IP reputation, and common web rules. Ordinary allowed traffic stays off the chart.
- Findings in the style of GuardDuty and Security Hub. High and critical findings also open an alert.
- Device posture and patch status.
- An audit log that exports as JSON or CSV.
- A fix list. Read-only checks look for the usual account gaps (public buckets, open admin ports, missing MFA, trail or detector turned off, and findings already stored). A short external look connects to public endpoints and reads the certificate and security headers. It sends no exploit payload.

## How it is built

One AWS Amplify Gen 2 application in us-east-1. The same build is the marketing site and the login-protected dashboard. The marketing host is the apex domain. The dashboard is the `/app` path, which is also what the app subdomain opens.

- The interface is React on Vite. Public routes are prerendered to HTML.
- Sign-in is Amazon Cognito. Email is the username, self-service sign-up is off, and an authenticator app can be required. An admins group can open every tenant. Every other user is limited to the tenant id on the token.
- Tenant data is AppSync and DynamoDB. Each child row carries the tenant id, and the owner rules compare that field to the token.
- One Lambda is the ingest door. It maps GuardDuty, Security Hub, WAF blocks, device scans, and patch records onto the tenant, and it stores an unrecognized event as an audit row. A retried event does not create a second finding.
- Client onboarding is CloudFormation the client launches in their own account: CloudTrail, Config, GuardDuty with Security Hub, Inspector, an evidence bucket with Object Lock, and a WAF web ACL. A read role is assumed only when an external id matches. A separate response role covers edge updates, evidence writes, and patch installs.
- Stripe Checkout and the Customer Portal are the billing seam. Card and bank numbers are not stored in Caelus. Amounts on the public site stay at "contact us." The price ids live in the billing configuration, not on the marketing page.

Continuous integration typechecks the app and the functions, runs the tests, and lints the templates. It does not deploy, and it does not use AWS credentials.

## Stack

TypeScript, React, Vite, AWS Amplify Gen 2, Amazon Cognito, AppSync, DynamoDB, Lambda, EventBridge, AWS WAF, CloudFormation, and Stripe.
