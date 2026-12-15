variable "region" {
  type    = string
  default = "ams3"
}

variable "cluster_name" {
  type    = string
  default = "scryer-demo"
}

# An exact slug, never "latest": a new patch release would otherwise turn an unchanged apply into
# an upgrade. `doctl kubernetes options versions` lists what DigitalOcean offers.
variable "kubernetes_version" {
  type    = string
  default = "1.37.2-do.2"
}

variable "workers_size" {
  type    = string
  default = "s-2vcpu-4gb"
}

variable "workers_count" {
  type    = number
  default = 3
}

variable "enable_batch_pool" {
  type    = bool
  default = true
}

variable "batch_size" {
  type    = string
  default = "s-2vcpu-2gb"
}

variable "batch_max_nodes" {
  type    = number
  default = 2
}

variable "tags" {
  type    = list(string)
  default = ["kubescryer", "terraform", "demo"]
}
