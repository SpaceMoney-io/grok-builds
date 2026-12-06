# AWS-easy

The repository is named AWS-easy. The product is Stacky, at [stackyaws.com](https://www.stackyaws.com).

Stacky is a visual AWS builder for beginners. Blocks go on a plate, the ones that belong together snap, and a plain-language story explains the picture. The download is a real CloudFormation template or a small AWS CDK app. Deployment happens later, in an AWS account the operator controls. The builder itself turns nothing on.

## Blocks

Each block is one AWS service. A snap becomes real wiring where it can: an HTTP API in front of Lambda, CloudFront in front of S3 with origin access control, a queue feeding a function, a topic fan-out, an EventBridge rule, a state machine, and IAM permissions limited to the resources on the plate. Computers, databases, and containers sit in a VPC. A database password is left to Secrets Manager instead of being written into the template.

The plate includes S3, Lambda, API Gateway, DynamoDB, RDS, EC2, CloudFront, Cognito, SQS, SNS, EventBridge, Step Functions, ECS on Fargate, VPC, Route 53, CloudWatch Logs, a Bedrock guardrail, and Amplify Hosting.

Three starter plates ship with it: a website, a photo-sharing app, and a chatbot.

A few limits of this version are stated in the product: a function ships with a tiny starter program, a new bucket is empty, and anything that bills by the hour says so on the download screen. A custom domain still needs a certificate added later. The CloudFront address works with HTTPS on its own.

## How it is built

TypeScript and Vite. Tests cover the snap rules and run cfn-lint on every starter plate plus a plate that uses every block. Plates saved in the browser stay in local storage on that device.

The public site is AWS Amplify Hosting from the main branch, in us-east-1. The build is static HTML for the guides, and the builder at `/app`. iOS and Android wrap the same build with Capacitor and open straight into the builder. The privacy policy is on the site. The apps ship without ads or an analytics SDK.

## Stack

TypeScript, Vite, CloudFormation, AWS CDK, cfn-lint, AWS Amplify Hosting, and Capacitor.
