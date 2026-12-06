locals {
  name      = var.deployment_id
  namespace = "opspilot"
  tags = {
    Project          = "OpsPilot"
    Scope            = "N21-demonstration"
    Environment      = var.deployment_id
    Owner            = var.owner
    ExpiresAt        = var.expires_at
    BudgetUSD        = tostring(var.budget_usd)
    RunHours         = tostring(var.run_hours)
    AuthorizationRef = var.authorization_reference
    ManagedBy        = "Terraform"
  }
}
resource "aws_vpc" "main" {
  cidr_block           = "10.86.0.0/16"
  enable_dns_support   = true
  enable_dns_hostnames = true
  tags                 = { Name = local.name }
}
resource "aws_subnet" "private" {
  count                   = 2
  vpc_id                  = aws_vpc.main.id
  cidr_block              = cidrsubnet(aws_vpc.main.cidr_block, 4, count.index)
  availability_zone       = var.availability_zones[count.index]
  map_public_ip_on_launch = false
  tags                    = { Name = "${local.name}-private-${count.index}", "kubernetes.io/role/internal-elb" = "1" }
}
resource "aws_subnet" "public" {
  count                   = 2
  vpc_id                  = aws_vpc.main.id
  cidr_block              = cidrsubnet(aws_vpc.main.cidr_block, 8, 32 + count.index)
  availability_zone       = var.availability_zones[count.index]
  map_public_ip_on_launch = false
  tags                    = merge({ Name = "${local.name}-public-${count.index}" }, var.alb_scheme == "internet-facing" ? { "kubernetes.io/role/elb" = "1" } : {})
}
resource "aws_subnet" "database" {
  count                   = 2
  vpc_id                  = aws_vpc.main.id
  cidr_block              = cidrsubnet(aws_vpc.main.cidr_block, 8, 48 + count.index)
  availability_zone       = var.availability_zones[count.index]
  map_public_ip_on_launch = false
  tags                    = { Name = "${local.name}-database-${count.index}" }
}
resource "aws_internet_gateway" "main" { vpc_id = aws_vpc.main.id }
resource "aws_route_table" "public" {
  vpc_id = aws_vpc.main.id
  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.main.id
  }
}
resource "aws_route_table_association" "public" {
  count          = 2
  subnet_id      = aws_subnet.public[count.index].id
  route_table_id = aws_route_table.public.id
}
resource "aws_eip" "nat" { domain = "vpc" }
resource "aws_nat_gateway" "main" {
  allocation_id = aws_eip.nat.id
  subnet_id     = aws_subnet.public[0].id
  depends_on    = [aws_internet_gateway.main]
}
resource "aws_route_table" "private" {
  vpc_id = aws_vpc.main.id
  route {
    cidr_block     = "0.0.0.0/0"
    nat_gateway_id = aws_nat_gateway.main.id
  }
}
resource "aws_route_table_association" "private" {
  count          = 2
  subnet_id      = aws_subnet.private[count.index].id
  route_table_id = aws_route_table.private.id
}
# RDS subnets have no default route to either the NAT gateway or the Internet.
resource "aws_route_table" "database" { vpc_id = aws_vpc.main.id }
resource "aws_route_table_association" "database" {
  count          = 2
  subnet_id      = aws_subnet.database[count.index].id
  route_table_id = aws_route_table.database.id
}
resource "aws_vpc_endpoint" "s3" {
  vpc_id            = aws_vpc.main.id
  service_name      = "com.amazonaws.${var.region}.s3"
  vpc_endpoint_type = "Gateway"
  route_table_ids   = [aws_route_table.private.id]
}
resource "aws_security_group" "nodes" {
  name_prefix = "${local.name}-nodes-"
  description = "Private custom Auto Mode nodes; no public node ingress."
  vpc_id      = aws_vpc.main.id
}
resource "aws_security_group" "database" {
  name_prefix = "${local.name}-rds-"
  description = "PostgreSQL only from explicitly selected private application nodes."
  vpc_id      = aws_vpc.main.id
}
resource "aws_security_group" "alb" {
  name_prefix = "${local.name}-alb-"
  description = "Prepared HTTPS-only ALB security boundary; no ALB is deployed here."
  vpc_id      = aws_vpc.main.id
}
resource "aws_vpc_security_group_ingress_rule" "alb_https" {
  description       = "Approved clients to the future ALB HTTPS listener only."
  for_each          = var.alb_client_cidrs
  security_group_id = aws_security_group.alb.id
  cidr_ipv4         = each.value
  from_port         = 443
  to_port           = 443
  ip_protocol       = "tcp"
}
resource "aws_vpc_security_group_ingress_rule" "database_nodes" {
  description                  = "Selected application nodes to private PostgreSQL."
  security_group_id            = aws_security_group.database.id
  referenced_security_group_id = aws_security_group.nodes.id
  from_port                    = 5432
  to_port                      = 5432
  ip_protocol                  = "tcp"
}
resource "aws_vpc_security_group_egress_rule" "nodes_database" {
  description                  = "Application node connections to the private PostgreSQL security group."
  security_group_id            = aws_security_group.nodes.id
  referenced_security_group_id = aws_security_group.database.id
  from_port                    = 5432
  to_port                      = 5432
  ip_protocol                  = "tcp"
}
resource "aws_vpc_security_group_ingress_rule" "nodes_self" {
  description                  = "Private same-group node and pod transport; workload NetworkPolicy is a separate boundary."
  security_group_id            = aws_security_group.nodes.id
  referenced_security_group_id = aws_security_group.nodes.id
  ip_protocol                  = "-1"
}
resource "aws_vpc_security_group_egress_rule" "nodes_self" {
  description                  = "Private same-group node and pod transport; workload NetworkPolicy is a separate boundary."
  security_group_id            = aws_security_group.nodes.id
  referenced_security_group_id = aws_security_group.nodes.id
  ip_protocol                  = "-1"
}
resource "aws_vpc_security_group_egress_rule" "nodes_https" {
  description       = "Approved destination networks for node HTTPS via NAT; no domain allowlist claim."
  for_each          = var.node_https_egress_cidrs
  security_group_id = aws_security_group.nodes.id
  cidr_ipv4         = each.value
  from_port         = 443
  to_port           = 443
  ip_protocol       = "tcp"
}
resource "aws_vpc_security_group_egress_rule" "nodes_dns" {
  description       = "Node DNS to the VPC resolver only."
  for_each          = toset(["tcp", "udp"])
  security_group_id = aws_security_group.nodes.id
  cidr_ipv4         = "10.86.0.2/32"
  from_port         = 53
  to_port           = 53
  ip_protocol       = each.value
}
resource "aws_security_group" "argocd_endpoint" {
  name_prefix = "${local.name}-argocd-"
  description = "Private managed Argo HTTPS from approved operator networks only."
  vpc_id      = aws_vpc.main.id
}
resource "aws_vpc_security_group_ingress_rule" "argocd_operator" {
  description       = "Approved routed operator networks to the private Argo endpoint."
  for_each          = var.operator_private_cidrs
  security_group_id = aws_security_group.argocd_endpoint.id
  cidr_ipv4         = each.value
  from_port         = 443
  to_port           = 443
  ip_protocol       = "tcp"
}
resource "aws_vpc_endpoint" "argocd" {
  vpc_id              = aws_vpc.main.id
  service_name        = "com.amazonaws.${var.region}.eks-capabilities"
  vpc_endpoint_type   = "Interface"
  subnet_ids          = aws_subnet.private[*].id
  security_group_ids  = [aws_security_group.argocd_endpoint.id]
  private_dns_enabled = false
}

# Cloud workloads use TLS on both target groups. The controller must not widen
# backend rules; application Ingress explicitly binds this ALB security group.
resource "aws_vpc_security_group_egress_rule" "alb_workloads" {
  for_each                     = toset(["8000", "8443"])
  description                  = "Prepared ALB to explicit application TLS target port only."
  security_group_id            = aws_security_group.alb.id
  referenced_security_group_id = aws_security_group.nodes.id
  from_port                    = tonumber(each.value)
  to_port                      = tonumber(each.value)
  ip_protocol                  = "tcp"
}
resource "aws_vpc_security_group_ingress_rule" "workloads_alb" {
  for_each                     = toset(["8000", "8443"])
  description                  = "Application TLS target port from the prepared ALB security group only."
  security_group_id            = aws_security_group.nodes.id
  referenced_security_group_id = aws_security_group.alb.id
  from_port                    = tonumber(each.value)
  to_port                      = tonumber(each.value)
  ip_protocol                  = "tcp"
}
