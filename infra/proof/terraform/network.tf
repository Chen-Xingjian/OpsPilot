locals {
  namespace = "opspilot-proof"
  tags = {
    Project          = "OpsPilot"
    Scope            = "N04-proof-only"
    ProofId          = var.proof_id
    Owner            = var.owner
    ExpiresAt        = var.expires_at
    BudgetUSD        = tostring(var.budget_usd)
    ProofHours       = tostring(var.proof_hours)
    AuthorizationRef = var.authorization_reference
    ManagedBy        = "Terraform"
  }
}

resource "aws_vpc" "proof" {
  cidr_block           = "10.86.0.0/16"
  enable_dns_support   = true
  enable_dns_hostnames = true
  tags                 = { Name = var.proof_id }
}

resource "aws_subnet" "private" {
  count                   = 2
  vpc_id                  = aws_vpc.proof.id
  cidr_block              = cidrsubnet(aws_vpc.proof.cidr_block, 4, count.index)
  availability_zone       = var.availability_zones[count.index]
  map_public_ip_on_launch = false
  tags = {
    Name                              = "${var.proof_id}-private-${count.index}"
    "kubernetes.io/role/internal-elb" = "1"
  }
}

resource "aws_subnet" "nat" {
  vpc_id                  = aws_vpc.proof.id
  cidr_block              = cidrsubnet(aws_vpc.proof.cidr_block, 8, 32)
  availability_zone       = var.availability_zones[0]
  map_public_ip_on_launch = false
  tags                    = { Name = "${var.proof_id}-nat-only" }
}

resource "aws_internet_gateway" "proof" {
  vpc_id = aws_vpc.proof.id
}

resource "aws_route_table" "nat" {
  vpc_id = aws_vpc.proof.id
  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.proof.id
  }
}

resource "aws_route_table_association" "nat" {
  subnet_id      = aws_subnet.nat.id
  route_table_id = aws_route_table.nat.id
}

resource "aws_eip" "nat" {
  domain = "vpc"
}

resource "aws_nat_gateway" "proof" {
  allocation_id = aws_eip.nat.id
  subnet_id     = aws_subnet.nat.id
  depends_on    = [aws_internet_gateway.proof]
}

resource "aws_route_table" "private" {
  vpc_id = aws_vpc.proof.id
  route {
    cidr_block     = "0.0.0.0/0"
    nat_gateway_id = aws_nat_gateway.proof.id
  }
}

resource "aws_route_table_association" "private" {
  count          = 2
  subnet_id      = aws_subnet.private[count.index].id
  route_table_id = aws_route_table.private.id
}

resource "aws_security_group" "argocd_endpoint" {
  name_prefix = "${var.proof_id}-argocd-"
  description = "Private Argo UI/API HTTPS from the approved private operator networks only."
  vpc_id      = aws_vpc.proof.id
}

resource "aws_vpc_security_group_ingress_rule" "argocd_operator" {
  for_each          = var.operator_private_cidrs
  security_group_id = aws_security_group.argocd_endpoint.id
  cidr_ipv4         = each.value
  from_port         = 443
  to_port           = 443
  ip_protocol       = "tcp"
}

resource "aws_vpc_endpoint" "argocd" {
  vpc_id             = aws_vpc.proof.id
  service_name       = "com.amazonaws.${var.region}.eks-capabilities"
  vpc_endpoint_type  = "Interface"
  subnet_ids         = aws_subnet.private[*].id
  security_group_ids = [aws_security_group.argocd_endpoint.id]
  # The capability service configures its private hostname from the VPCE IDs.
  private_dns_enabled = false
}
