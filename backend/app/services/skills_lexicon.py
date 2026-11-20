"""Common skills used to spot what a listing asks for that the resume doesn't show.

Only used to *report* gaps (and to measure overlap). Users' own skills are always matched too,
so this list doesn't need to be exhaustive.
"""

SKILLS: tuple[str, ...] = (
    # languages
    "Python", "Java", "JavaScript", "TypeScript", "Go", "Golang", "Rust", "C++", "C#", "Ruby",
    "PHP", "Scala", "Kotlin", "Swift", "Objective-C", "R", "MATLAB", "Perl", "Elixir", "Haskell",
    "Dart", "Lua", "Bash", "PowerShell", "SQL", "PL/SQL", "T-SQL", "COBOL", "Fortran", "Julia",
    # web / frameworks
    "React", "Angular", "Vue", "Svelte", "Next.js", "Node.js", "Express", "Django", "Flask",
    "FastAPI", "Spring", "Spring Boot", "Rails", "Laravel", ".NET", "ASP.NET", "GraphQL", "REST",
    "gRPC", "HTML", "CSS", "Tailwind", "jQuery", "Redux", "Flutter", "React Native",
    # data
    "PostgreSQL", "MySQL", "SQL Server", "Oracle", "MongoDB", "Redis", "Cassandra", "DynamoDB",
    "Elasticsearch", "Snowflake", "BigQuery", "Redshift", "Databricks", "Spark", "Hadoop",
    "Kafka", "Airflow", "dbt", "Pandas", "NumPy", "Tableau", "Power BI", "Looker", "Excel",
    "ETL", "Data Warehousing",
    # ML / AI
    "Machine Learning", "Deep Learning", "PyTorch", "TensorFlow", "scikit-learn", "NLP",
    "Computer Vision", "LLM", "MLOps", "Statistics",
    # cloud / infra
    "AWS", "Azure", "GCP", "Google Cloud", "Docker", "Kubernetes", "Terraform", "Ansible",
    "Helm", "Jenkins", "GitHub Actions", "GitLab CI", "CI/CD", "Linux", "Nginx", "Prometheus",
    "Grafana", "Datadog", "Celery", "RabbitMQ", "Microservices", "Serverless",
    # practices / security
    "Git", "Agile", "Scrum", "Kanban", "TDD", "OAuth", "SAML", "Security", "Networking",
    "Penetration Testing", "SIEM", "ISO 27001", "SOC 2",
    # design / product / business
    "Figma", "Sketch", "Adobe Photoshop", "Illustrator", "UX", "UI Design", "Product Management",
    "Project Management", "Jira", "Confluence", "Salesforce", "SAP", "HubSpot", "SEO", "SEM",
    "Google Analytics", "Copywriting", "Customer Service", "Sales", "Accounting", "Bookkeeping",
    "QuickBooks", "Financial Modeling", "Budgeting", "Payroll", "Recruiting", "Negotiation",
    # health / trades (common in the dataset)
    "CPR", "BLS", "ACLS", "EMR", "Epic", "HIPAA", "Nursing", "Phlebotomy", "Forklift", "CDL",
    "AutoCAD", "SolidWorks", "Revit", "PLC", "Six Sigma", "Lean",
)  # fmt: skip
