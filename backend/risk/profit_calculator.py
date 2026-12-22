"""Net profit engine (Phase 7).

Net Profit = Final Output - Borrowed Amount - Flash Loan Fee - Gas Cost
             - Other Execution Costs

All terms normalized to one denomination before comparison. Loan-size
optimization tests multiple borrow sizes rather than assuming max."""
