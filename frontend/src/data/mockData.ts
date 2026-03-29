export const aggregateData = {
  kpis: {
    totalRevenue: 124500,
    activeUsers: 8432,
    newSignups: 1240,
    conversionRate: 4.2,
  },
  revenueOverTime: [
    { month: 'Jan', revenue: 12000 },
    { month: 'Feb', revenue: 15000 },
    { month: 'Mar', revenue: 18000 },
    { month: 'Apr', revenue: 16000 },
    { month: 'May', revenue: 21000 },
    { month: 'Jun', revenue: 24000 },
    { month: 'Jul', revenue: 22000 },
    { month: 'Aug', revenue: 26000 },
    { month: 'Sep', revenue: 29000 },
    { month: 'Oct', revenue: 31000 },
    { month: 'Nov', revenue: 35000 },
    { month: 'Dec', revenue: 42000 },
  ],
  usersByCategory: [
    { category: 'Enterprise', users: 1200 },
    { category: 'Pro', users: 3400 },
    { category: 'Basic', users: 3832 },
  ]
};

export const getAggregateDataString = () => {
  return JSON.stringify(aggregateData, null, 2);
};
